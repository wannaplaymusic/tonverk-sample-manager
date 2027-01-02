"""Groups classified samples by (genre, drum_type) and packs them into N-slot DrumKits."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from .config import PackingConfig
from .models import DrumKit, KitSlot, PackingReport, SampleEntry, SlotSpec
from .scanner import natural_sort_key


class DrumKitPacker:
    """Packs classified samples into fixed-size drum kits with configurable remainder policy."""

    def __init__(
        self,
        packing_config: PackingConfig,
        slot_specs: tuple[SlotSpec, ...],
        *,
        deduplicate: bool = True,
    ) -> None:
        self.config = packing_config
        self.slot_specs = slot_specs
        self.deduplicate = deduplicate

    def pack(self, entries: Iterable[SampleEntry]) -> PackingReport:
        report = PackingReport()
        buckets: dict[tuple[str, str], list[SampleEntry]] = defaultdict(list)

        for entry in entries:
            if entry.excluded:
                report.excluded_samples.append(entry)
                continue
            if not entry.genre or not entry.drum_type:
                report.unclassified_samples.append(entry)
                continue
            if entry.is_loop:
                report.loop_samples.append(entry)
                continue
            buckets[(entry.genre, entry.drum_type)].append(entry)

        slots_per_kit = self.config.slots_per_kit

        for (genre, drum_type) in sorted(buckets.keys(), key=lambda k: (k[0].lower(), k[1].lower())):
            raw_samples = sorted(
                buckets[(genre, drum_type)],
                key=lambda s: (natural_sort_key(s.top_folder), natural_sort_key(s.rel_path)),
            )

            # Deduplicate byte-identical WAVs within the same (genre, drum_type) bucket
            if self.deduplicate:
                seen_hashes: set[str] = set()
                samples: list[SampleEntry] = []
                for s in raw_samples:
                    if s.content_hash and s.content_hash in seen_hashes:
                        report.duplicate_samples.append(s)
                        continue
                    if s.content_hash:
                        seen_hashes.add(s.content_hash)
                    samples.append(s)
            else:
                samples = raw_samples

            kit_idx = 1
            for start in range(0, len(samples), slots_per_kit):
                chunk = samples[start : start + slots_per_kit]
                is_partial = len(chunk) < slots_per_kit

                if is_partial:
                    if (
                        self.config.remainder_policy == "skip"
                        or len(chunk) < self.config.min_samples_for_partial
                    ):
                        report.skipped_remainders.append((genre, drum_type, chunk))
                        continue

                kit_name = self.config.kit_name_template.format(
                    genre=genre,
                    drum_type=drum_type,
                    index=kit_idx,
                )
                kit_slots = [
                    KitSlot(
                        slot_index=i,
                        pitch=self.slot_specs[i].pitch,
                        key_center=self.slot_specs[i].key_center,
                        sample=sample,
                    )
                    for i, sample in enumerate(chunk)
                ]
                report.kits.append(
                    DrumKit(
                        name=kit_name,
                        genre=genre,
                        drum_type=drum_type,
                        kit_index=kit_idx,
                        slots=kit_slots,
                        is_partial=is_partial,
                    )
                )
                kit_idx += 1

        return report


_AXIS_LABELS = {
    "decay": "Decay",
    "bright": "Bright",
}


def _gradient_sort_key(sample: SampleEntry, axis: str) -> tuple[float, tuple[object, ...]]:
    """Sort key placing shortest/darkest on the left (slot 1) and longest/brightest on the right (slot 8)."""
    if axis == "decay":
        base = (
            sample.effective_decay_sec
            if sample.effective_decay_sec is not None
            else (sample.duration_sec if sample.duration_sec is not None else 0.0)
        )
        # Gentle semantic anchor for Hi-Hats so explicit Closed/Open tags break close ties cleanly
        if sample.drum_type == "Hat":
            if sample.hat_openness_hint < 0:
                base *= 0.85
            elif sample.hat_openness_hint > 0:
                base *= 1.15
        metric = base
    elif axis == "bright":
        metric = sample.brightness_hz if sample.brightness_hz is not None else 0.0
    else:
        raise ValueError(f"Unsupported gradient axis: {axis!r}")

    return (metric, natural_sort_key(sample.rel_path))


def _stratified_gradient_chunks(
    sorted_samples: list[SampleEntry],
    slots_per_kit: int,
) -> list[list[SampleEntry]]:
    """Split sorted samples into kits where EVERY kit spans the full 0% -> 100% gradient.

    For N <= K: returns a single kit already sorted left -> right.
    For N > K: divides sorted samples into K quantile strata and deals one sample
    from each stratum into each full kit, then deals any leftover samples (in
    sorted order) into the final partial kit.
    """
    n = len(sorted_samples)
    if n == 0:
        return []
    if n <= slots_per_kit:
        return [list(sorted_samples)]

    # Partition into `slots_per_kit` contiguous quantile strata
    strata: list[list[SampleEntry]] = []
    for i in range(slots_per_kit):
        start = (i * n) // slots_per_kit
        end = ((i + 1) * n) // slots_per_kit
        strata.append(sorted_samples[start:end])

    num_full = n // slots_per_kit
    chunks: list[list[SampleEntry]] = []
    for kit_i in range(num_full):
        chunks.append([stratum[kit_i] for stratum in strata])

    # Collect remaining samples from strata that had (num_full + 1) items;
    # preserving stratum order keeps them monotonically sorted left -> right.
    remainder = [
        stratum[num_full]
        for stratum in strata
        if len(stratum) > num_full
    ]
    if remainder:
        chunks.append(remainder)

    return chunks


class GradientKitPacker:
    """Packs classified samples into acoustic-gradient 1x8 DrumKits (Decay & Brightness).

    Each kit spans the full spectrum from left (Subtrack 1) to right (Subtrack 8):
      - decay  : Short/Tight (Closed) -> Long/Open (Release)
      - bright : Dark/Warm -> Bright/Crisp
    """

    def __init__(
        self,
        packing_config: PackingConfig,
        slot_specs: tuple[SlotSpec, ...],
        *,
        deduplicate: bool = True,
    ) -> None:
        self.config = packing_config
        self.slot_specs = slot_specs
        self.deduplicate = deduplicate

    def _axes_for_drum_type(self, drum_type: str) -> tuple[str, ...]:
        override = self.config.gradient_drum_axes.get(drum_type.lower())
        if override:
            return override
        return self.config.gradient_axes

    def pack(self, entries: Iterable[SampleEntry]) -> PackingReport:
        report = PackingReport()
        buckets: dict[tuple[str, str], list[SampleEntry]] = defaultdict(list)

        for entry in entries:
            if entry.excluded:
                report.excluded_samples.append(entry)
                continue
            if not entry.genre or not entry.drum_type:
                report.unclassified_samples.append(entry)
                continue
            if entry.is_loop:
                report.loop_samples.append(entry)
                continue
            buckets[(entry.genre, entry.drum_type)].append(entry)

        slots_per_kit = self.config.slots_per_kit

        for (genre, drum_type) in sorted(
            buckets.keys(), key=lambda k: (k[0].lower(), k[1].lower())
        ):
            raw_samples = sorted(
                buckets[(genre, drum_type)],
                key=lambda s: (natural_sort_key(s.top_folder), natural_sort_key(s.rel_path)),
            )

            if self.deduplicate:
                seen_hashes: set[str] = set()
                samples: list[SampleEntry] = []
                for s in raw_samples:
                    if s.content_hash and s.content_hash in seen_hashes:
                        report.duplicate_samples.append(s)
                        continue
                    if s.content_hash:
                        seen_hashes.add(s.content_hash)
                    samples.append(s)
            else:
                samples = raw_samples

            for axis in self._axes_for_drum_type(drum_type):
                axis_label = _AXIS_LABELS[axis]
                ordered = sorted(samples, key=lambda s: _gradient_sort_key(s, axis))
                chunks = _stratified_gradient_chunks(ordered, slots_per_kit)

                kit_idx = 1
                for chunk in chunks:
                    is_partial = len(chunk) < slots_per_kit
                    if is_partial:
                        if (
                            self.config.remainder_policy == "skip"
                            or len(chunk) < self.config.min_samples_for_partial
                        ):
                            report.skipped_remainders.append(
                                (genre, f"{drum_type}-{axis_label}", chunk)
                            )
                            continue

                    kit_name = self.config.gradient_kit_name_template.format(
                        genre=genre,
                        drum_type=drum_type,
                        axis=axis_label,
                        index=kit_idx,
                    )
                    kit_slots = [
                        KitSlot(
                            slot_index=i,
                            pitch=self.slot_specs[i].pitch,
                            key_center=self.slot_specs[i].key_center,
                            sample=sample,
                        )
                        for i, sample in enumerate(chunk)
                    ]
                    report.kits.append(
                        DrumKit(
                            name=kit_name,
                            genre=genre,
                            drum_type=drum_type,
                            kit_index=kit_idx,
                            slots=kit_slots,
                            is_partial=is_partial,
                        )
                    )
                    kit_idx += 1

        return report
