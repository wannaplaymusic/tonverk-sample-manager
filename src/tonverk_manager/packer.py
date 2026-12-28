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
