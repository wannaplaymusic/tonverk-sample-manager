"""Genre extraction and drum-type classification rules engine."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable

from .audio_meta import analyze_oneshot_features, detect_loop, inspect_wav
from .config import AudioAnalysisConfig, DrumClassificationConfig, GenreConfig
from .models import SampleEntry

_SMALL_WORDS = {"and", "of", "the", "in", "on", "to", "n", "&"}


class GenreClassifier:
    """Extracts and normalizes musical genre from top-level pack folder names."""

    def __init__(self, config: GenreConfig) -> None:
        self.config = config
        words = sorted(config.strip_suffix_words, key=len, reverse=True)
        words_pattern = "|".join(re.escape(w) for w in words)
        # Matches trailing patterns like:
        #   "Pack 1", "Kit 02", "Vol. 3", "Vol 2", "v1", "#3", "(1)", " 2"
        # Note: bare trailing numbers require whitespace (not hyphen) so hardware model
        # names like "ER-1", "TR-808", "TR-909" are preserved intact.
        self._suffix_re = re.compile(
            rf"""
            (?:
                [\s._\-–—]+
                (?:
                    (?:{words_pattern})\.?(?:[\s._\-]*\d+[a-z]?)?   # Pack 1 / Kit 2 / Vol. 3 / Sample
                    | v\d+(?:\.\d+)?                                # v1 / v2.0
                    | \#\d+                                         # #1
                    | \(\d+\)                                       # (1)
                )
                | \s+\d+                                            # space + trailing number
            )+
            \s*$
            """,
            re.IGNORECASE | re.VERBOSE,
        )
        # Compiled subpath genre rerouting rules for generic container buckets
        self._subpath_genre_res: list[tuple[str, re.Pattern[str]]] = []
        for target_genre, keywords in config.subpath_genre_rules.items():
            if not keywords:
                continue
            escaped = [re.escape(kw) for kw in sorted(keywords, key=len, reverse=True)]
            pattern = re.compile(
                "|".join(rf"(?<![a-zA-Z]){kw}(?![a-zA-Z])" for kw in escaped),
                re.IGNORECASE,
            )
            self._subpath_genre_res.append((target_genre, pattern))

    def is_excluded(self, folder_name: str) -> bool:
        return folder_name.lower() in self.config.exclude_folders

    def is_container(self, folder_name: str) -> bool:
        return folder_name.lower() in self.config.container_folders

    def effective_source_label(self, entry: SampleEntry) -> str:
        """Return the logical source folder label (expands container folders to 2nd level)."""
        if self.is_container(entry.top_folder) and entry.subfolders:
            return f"{entry.top_folder}/{entry.subfolders[0]}"
        return entry.top_folder

    def extract_genre_for_entry(self, entry: SampleEntry) -> str:
        if self.is_container(entry.top_folder) and entry.subfolders:
            base_genre = self.extract_genre(entry.subfolders[0])
        else:
            base_genre = self.extract_genre(entry.top_folder)

        # If the sample landed in a generic container bucket (e.g. Kits / Individual Hits / Shaker),
        # check deeper subfolders and filename for explicit musical genre tags.
        if (
            self._subpath_genre_res
            and base_genre.lower() in self.config.reroute_generic_genres
        ):
            search_texts = list(entry.subfolders[1:]) + [entry.stem]
            for text in search_texts:
                for target_genre, pattern in self._subpath_genre_res:
                    if pattern.search(text):
                        return target_genre

        return base_genre

    def extract_genre(self, folder_name: str) -> str:
        # 1. Exact override takes highest priority
        if folder_name in self.config.overrides:
            return self.config.overrides[folder_name]

        # 2. Strip trailing Pack/Kit/Vol/number suffixes
        cleaned = self._suffix_re.sub("", folder_name).strip(" -_.")
        if not cleaned:
            cleaned = folder_name.strip()

        # Collapse repeated internal whitespace
        cleaned = re.sub(r"\s+", " ", cleaned)

        # 3. Check case-insensitive alias table
        alias_key = cleaned.lower()
        if alias_key in self.config.aliases:
            return self.config.aliases[alias_key]

        # 4. Smart-case normalization: preserve intentional mixed/upper case
        #    (e.g., IDM, LoFi, TechHouse, Juke-Footwork) while capitalizing
        #    plain lowercase words like "techno" in "Dub techno".
        return self._smart_title_case(cleaned)

    @staticmethod
    def _smart_title_case(text: str) -> str:
        tokens = text.split(" ")
        result: list[str] = []
        for idx, token in enumerate(tokens):
            if not token:
                continue
            # If token already has any uppercase letter (IDM, LoFi, TechHouse, Dub), keep it
            if any(ch.isupper() for ch in token):
                result.append(token)
            elif idx > 0 and token.lower() in _SMALL_WORDS:
                result.append(token.lower())
            else:
                result.append(token[:1].upper() + token[1:])
        return " ".join(result)


class DrumClassifier:
    """Classifies audio samples into drum categories using ordered keyword rules."""

    def __init__(self, config: DrumClassificationConfig) -> None:
        self.config = config
        self._compiled_rules: list[tuple[str, re.Pattern[str]]] = []
        for rule in config.rules:
            if not rule.keywords:
                continue
            # Longest keywords first so multi-char tokens match before short ones
            escaped = [re.escape(kw) for kw in sorted(rule.keywords, key=len, reverse=True)]
            if config.word_boundary:
                # Separator-aware boundary: allows digits/underscores/hyphens/spaces around keyword
                # e.g. "1-Kick", "BD_01", "HH02", "CH-1", "Closed_Hat_03"
                pattern_parts: list[str] = []
                for kw_raw, kw_esc in zip(
                    sorted(rule.keywords, key=len, reverse=True), escaped, strict=True
                ):
                    if len(kw_raw) <= 2:
                        # Strict non-letter boundary for short abbreviations (bd, sd, hh, ch, oh)
                        # Allows digits after (e.g., hh01, bd2) but not letters (e.g., "chord" won't match "ch")
                        pattern_parts.append(
                            rf"(?<![a-zA-Z]){kw_esc}(?![a-zA-Z])"
                        )
                    else:
                        pattern_parts.append(
                            rf"(?<![a-zA-Z]){kw_esc}(?:s)?(?![a-zA-Z])"
                        )
                pattern = re.compile("|".join(pattern_parts), re.IGNORECASE)
            else:
                pattern = re.compile("|".join(escaped), re.IGNORECASE)
            self._compiled_rules.append((rule.category, pattern))

    def classify_text(self, text: str) -> str | None:
        for category, pattern in self._compiled_rules:
            if pattern.search(text):
                return category
        return None

    def classify_sample(self, entry: SampleEntry) -> str | None:
        # 1. Primary check: filename stem (e.g. "1-Kick", "10-Hat", "14-Snare 2")
        matched = self.classify_text(entry.stem)
        if matched is not None:
            return matched

        # 2. Optional fallback: check subfolder names inside the pack (e.g. "Kicks/01.wav")
        if self.config.check_subfolders and entry.subfolders:
            for folder in reversed(entry.subfolders):
                matched = self.classify_text(folder)
                if matched is not None:
                    return matched

        return None


class SampleClassifier:
    """Combines GenreClassifier, DrumClassifier, and precision One-Shot/Loop audio analysis."""

    def __init__(
        self,
        genre_config: GenreConfig,
        drum_config: DrumClassificationConfig,
        audio_config: AudioAnalysisConfig | None = None,
    ) -> None:
        self.genre_classifier = GenreClassifier(genre_config)
        self.drum_classifier = DrumClassifier(drum_config)
        self.audio_config = audio_config or AudioAnalysisConfig()

    def classify_all(
        self,
        entries: Iterable[SampleEntry],
        *,
        analyze_audio: bool = True,
        analyze_features: bool = False,
    ) -> list[SampleEntry]:
        result: list[SampleEntry] = []
        need_wav_read = analyze_audio and (
            self.audio_config.filter_loops
            or self.audio_config.deduplicate
            or analyze_features
        )
        for entry in entries:
            if self.genre_classifier.is_excluded(entry.top_folder):
                entry.excluded = True
                entry.exclude_reason = "excluded_folder"
                entry.genre = None
                entry.drum_type = None
                entry.is_loop = False
                entry.loop_reason = ""
            else:
                entry.excluded = False
                entry.exclude_reason = None
                entry.genre = self.genre_classifier.extract_genre_for_entry(entry)
                entry.drum_type = self.drum_classifier.classify_sample(entry)
                entry.is_loop = False
                entry.loop_reason = ""

                # Only inspect WAV headers for matched drum candidates to keep SD card I/O fast
                if need_wav_read and entry.drum_type is not None:
                    info = inspect_wav(
                        entry.abs_path,
                        compute_hash=self.audio_config.deduplicate,
                    )
                    entry.duration_sec = info.duration_sec
                    entry.sample_rate = info.sample_rate
                    entry.bit_depth = info.bit_depth
                    entry.channels = info.channels
                    entry.content_hash = info.content_hash

                    if self.audio_config.filter_loops:
                        is_loop, reason = detect_loop(
                            entry.abs_path,
                            stem=entry.stem,
                            subfolders=entry.subfolders,
                            drum_type=entry.drum_type,
                            info=info,
                            default_max_sec=self.audio_config.default_max_oneshot_sec,
                            cymbal_max_sec=self.audio_config.cymbal_max_oneshot_sec,
                            enable_envelope_analysis=self.audio_config.enable_envelope_analysis,
                        )
                        entry.is_loop = is_loop
                        entry.loop_reason = reason

                    if analyze_features and not entry.is_loop:
                        feats = analyze_oneshot_features(
                            entry.abs_path,
                            info,
                            stem=entry.stem,
                            subfolders=entry.subfolders,
                            drum_type=entry.drum_type,
                        )
                        entry.effective_decay_sec = feats.effective_decay_sec
                        entry.brightness_hz = feats.brightness_hz
                        entry.hat_openness_hint = feats.hat_openness_hint
            result.append(entry)
        return result

    def summarize_folder_genres(
        self, entries: Iterable[SampleEntry]
    ) -> dict[str, list[str]]:
        """Return mapping of normalized genre -> sorted list of logical source folders."""
        mapping: dict[str, set[str]] = defaultdict(set)
        for entry in entries:
            if not entry.excluded and entry.genre:
                mapping[entry.genre].add(
                    self.genre_classifier.effective_source_label(entry)
                )
        return {genre: sorted(folders) for genre, folders in sorted(mapping.items())}
