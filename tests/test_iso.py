import hashlib
import json
import os
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from insomniac_asset_io.core import iso as iso_module
from insomniac_asset_io.core.errors import InsomniacError
from insomniac_asset_io.core.iso import (
    extract_game_iso_member,
    find_resistance_2_iso,
    game_level_cache_root,
    list_game_levels,
    list_resistance_2_levels,
    list_resistance_3_levels,
    parse_param_sfo,
    prepare_game_level,
    prepare_resistance_2_level,
    resolve_resistance_2_source,
    validate_game_iso,
)
from insomniac_asset_io.games.registry import (
    GAME_ADAPTERS,
    detect_game_iso,
)

SECTOR_SIZE = 2048


def _param_sfo(values: dict[str, str]) -> bytes:
    keys = bytearray()
    encoded_values = bytearray()
    entries = bytearray()
    key_offsets: dict[str, int] = {}
    value_offsets: dict[str, int] = {}
    for key, value in values.items():
        key_offsets[key] = len(keys)
        keys.extend(key.encode("utf-8") + b"\0")
        value_offsets[key] = len(encoded_values)
        encoded_values.extend(value.encode("utf-8") + b"\0")
    key_table = 20 + len(values) * 16
    value_table = (key_table + len(keys) + 3) & ~3
    for key, value in values.items():
        length = len(value.encode("utf-8")) + 1
        entries.extend(key_offsets[key].to_bytes(2, "little"))
        entries.extend((0x0204).to_bytes(2, "little"))
        entries.extend(length.to_bytes(4, "little"))
        entries.extend(length.to_bytes(4, "little"))
        entries.extend(value_offsets[key].to_bytes(4, "little"))
    payload = bytearray(value_table + len(encoded_values))
    payload[:4] = b"\0PSF"
    payload[4:8] = (0x00000101).to_bytes(4, "little")
    payload[8:12] = key_table.to_bytes(4, "little")
    payload[12:16] = value_table.to_bytes(4, "little")
    payload[16:20] = len(values).to_bytes(4, "little")
    payload[20 : 20 + len(entries)] = entries
    payload[key_table : key_table + len(keys)] = keys
    payload[value_table:] = encoded_values
    return bytes(payload)


def _directory_record(
    identifier: bytes,
    sector: int,
    length: int,
    *,
    directory: bool,
    multi_extent: bool = False,
) -> bytes:
    record_length = 33 + len(identifier) + (len(identifier) % 2 == 0)
    record = bytearray(record_length)
    record[0] = record_length
    record[2:6] = sector.to_bytes(4, "little")
    record[6:10] = sector.to_bytes(4, "big")
    record[10:14] = length.to_bytes(4, "little")
    record[14:18] = length.to_bytes(4, "big")
    record[25] = (0x02 if directory else 0) | (
        0x80 if multi_extent else 0
    )
    record[28:30] = (1).to_bytes(2, "little")
    record[30:32] = (1).to_bytes(2, "big")
    record[32] = len(identifier)
    record[33 : 33 + len(identifier)] = identifier
    return bytes(record)


def _write_directory(
    image: bytearray,
    sector: int,
    parent_sector: int,
    children: tuple[tuple[bytes, int, int, bool], ...],
) -> None:
    data = b"".join(
        (
            _directory_record(
                b"\0",
                sector,
                SECTOR_SIZE,
                directory=True,
            ),
            _directory_record(
                b"\1",
                parent_sector,
                SECTOR_SIZE,
                directory=True,
            ),
            *(
                _directory_record(
                    name,
                    child_sector,
                    length,
                    directory=directory,
                )
                for name, child_sector, length, directory in children
            ),
        )
    )
    offset = sector * SECTOR_SIZE
    image[offset : offset + len(data)] = data


def _minimal_game_iso(path: Path) -> bytes:
    sectors = 32
    image = bytearray(sectors * SECTOR_SIZE)
    payload = b"synthetic level archive"

    primary = memoryview(image)[16 * SECTOR_SIZE : 17 * SECTOR_SIZE]
    primary[0] = 1
    primary[1:6] = b"CD001"
    primary[6] = 1
    primary[80:84] = sectors.to_bytes(4, "little")
    primary[84:88] = sectors.to_bytes(4, "big")
    primary[128:130] = SECTOR_SIZE.to_bytes(2, "little")
    primary[130:132] = SECTOR_SIZE.to_bytes(2, "big")
    root = _directory_record(
        b"\0",
        20,
        SECTOR_SIZE,
        directory=True,
    )
    primary[156 : 156 + len(root)] = root

    terminator = memoryview(image)[17 * SECTOR_SIZE : 18 * SECTOR_SIZE]
    terminator[0] = 255
    terminator[1:6] = b"CD001"
    terminator[6] = 1

    _write_directory(
        image,
        20,
        20,
        ((b"PS3_GAME", 21, SECTOR_SIZE, True),),
    )
    _write_directory(
        image,
        21,
        20,
        ((b"USRDIR", 22, SECTOR_SIZE, True),),
    )
    _write_directory(
        image,
        22,
        21,
        ((b"PACKED", 23, SECTOR_SIZE, True),),
    )
    _write_directory(
        image,
        23,
        22,
        ((b"LEVELS", 24, SECTOR_SIZE, True),),
    )
    _write_directory(
        image,
        24,
        23,
        ((b"LOBBY", 25, SECTOR_SIZE, True),),
    )
    _write_directory(
        image,
        25,
        24,
        ((b"LEVEL_CACHED.PSARC;1", 26, len(payload), False),),
    )
    offset = 26 * SECTOR_SIZE
    image[offset : offset + len(payload)] = payload
    path.write_bytes(image)
    return payload


def _u40(value: int) -> bytes:
    return value.to_bytes(5, "big")


def _psarc(resources: dict[str, bytes]) -> bytes:
    block_size = 16
    names = tuple(resources)
    payloads = (
        ("\n".join(names) + "\n").encode(),
        *(resources[name] for name in names),
    )
    stored_blocks: list[list[bytes]] = []
    block_lengths: list[int] = []
    first_blocks: list[int] = []
    for payload in payloads:
        first_blocks.append(len(block_lengths))
        blocks: list[bytes] = []
        for offset in range(0, len(payload), block_size):
            raw = payload[offset : offset + block_size]
            compressed = zlib.compress(raw)
            if len(compressed) < len(raw):
                blocks.append(compressed)
                block_lengths.append(len(compressed))
            else:
                blocks.append(raw)
                block_lengths.append(0)
        stored_blocks.append(blocks)

    entry_count = len(payloads)
    toc_size = 32 + entry_count * 30 + len(block_lengths)
    file_offsets: list[int] = []
    cursor = toc_size
    for blocks in stored_blocks:
        file_offsets.append(cursor)
        cursor += sum(len(block) for block in blocks)

    def entry(
        digest: bytes,
        block_index: int,
        payload: bytes,
        file_offset: int,
    ) -> bytes:
        return (
            digest
            + struct.pack(">I", block_index)
            + _u40(len(payload))
            + _u40(file_offset)
        )

    entries = [
        entry(bytes(16), first_blocks[0], payloads[0], file_offsets[0])
    ]
    entries.extend(
        entry(
            hashlib.md5(
                name.encode(),
                usedforsecurity=False,
            ).digest(),
            first_blocks[index],
            payloads[index],
            file_offsets[index],
        )
        for index, name in enumerate(names, start=1)
    )
    header = struct.pack(
        ">4sHH4sIIIII",
        b"PSAR",
        1,
        2,
        b"zlib",
        toc_size,
        30,
        entry_count,
        block_size,
        0,
    )
    return (
        header
        + b"".join(entries)
        + bytes(block_lengths)
        + b"".join(
            block
            for blocks in stored_blocks
            for block in blocks
        )
    )


def _container_game_iso(path: Path, archive: bytes) -> None:
    sectors = 40
    image = bytearray(sectors * SECTOR_SIZE)
    primary = memoryview(image)[16 * SECTOR_SIZE : 17 * SECTOR_SIZE]
    primary[0] = 1
    primary[1:6] = b"CD001"
    primary[6] = 1
    primary[80:84] = sectors.to_bytes(4, "little")
    primary[84:88] = sectors.to_bytes(4, "big")
    primary[128:130] = SECTOR_SIZE.to_bytes(2, "little")
    primary[130:132] = SECTOR_SIZE.to_bytes(2, "big")
    root = _directory_record(
        b"\0",
        20,
        SECTOR_SIZE,
        directory=True,
    )
    primary[156 : 156 + len(root)] = root

    terminator = memoryview(image)[17 * SECTOR_SIZE : 18 * SECTOR_SIZE]
    terminator[0] = 255
    terminator[1:6] = b"CD001"
    terminator[6] = 1
    _write_directory(
        image,
        20,
        20,
        ((b"PS3_GAME", 21, SECTOR_SIZE, True),),
    )
    _write_directory(
        image,
        21,
        20,
        ((b"USRDIR", 22, SECTOR_SIZE, True),),
    )

    split = len(archive) // 2
    directory = b"".join(
        (
            _directory_record(
                b"\0",
                22,
                SECTOR_SIZE,
                directory=True,
            ),
            _directory_record(
                b"\1",
                21,
                SECTOR_SIZE,
                directory=True,
            ),
            _directory_record(
                b"GAME.PSARC;1",
                24,
                split,
                directory=False,
                multi_extent=True,
            ),
            _directory_record(
                b"GAME.PSARC;1",
                25,
                len(archive) - split,
                directory=False,
            ),
        )
    )
    directory_offset = 22 * SECTOR_SIZE
    image[directory_offset : directory_offset + len(directory)] = directory
    image[24 * SECTOR_SIZE : 24 * SECTOR_SIZE + split] = archive[:split]
    image[
        25 * SECTOR_SIZE : 25 * SECTOR_SIZE + len(archive) - split
    ] = archive[split:]
    path.write_bytes(image)


class Resistance2IsoTests(unittest.TestCase):
    def test_parses_bounded_param_sfo_strings(self):
        values = parse_param_sfo(
            _param_sfo(
                {
                    "TITLE_ID": "BCUS98127",
                    "VERSION": "02.00",
                }
            )
        )

        self.assertEqual(values["TITLE_ID"], "BCUS98127")
        self.assertEqual(values["VERSION"], "02.00")

    def test_rejects_invalid_param_sfo_ranges(self):
        data = bytearray(_param_sfo({"TITLE_ID": "BCUS98127"}))
        data[8:12] = (0xFFFF).to_bytes(4, "little")

        with self.assertRaisesRegex(
            InsomniacError,
            "invalid PARAM.SFO table offsets",
        ):
            parse_param_sfo(bytes(data))

    def test_tod_iso_identity_mismatch_fails_explicitly(self):
        with (
            mock.patch(
                "insomniac_asset_io.core.iso.read_game_iso_member",
                return_value=_param_sfo(
                    {
                        "TITLE_ID": "BCES00001",
                        "VERSION": "01.00",
                    }
                ),
            ),
            self.assertRaisesRegex(
                InsomniacError,
                "requires TITLE_ID BCUS98127",
            ),
        ):
            validate_game_iso(
                "wrong.iso",
                game_label="Tools of Destruction",
                expected_title_id="BCUS98127",
                expected_version="02.00",
            )

    def test_detects_resistance_3_iso(self):
        with mock.patch(
            "insomniac_asset_io.games.registry.validate_game_iso",
            return_value={
                "TITLE_ID": "BCUS98176",
                "VERSION": "01.00",
            },
        ):
            adapter = detect_game_iso("resistance_3.iso")

        self.assertIs(adapter, GAME_ADAPTERS["RESISTANCE_3"])

    def test_rejects_supported_title_with_wrong_version(self):
        with (
            mock.patch(
                "insomniac_asset_io.games.registry.validate_game_iso",
                return_value={
                    "TITLE_ID": "BCUS98120",
                    "VERSION": "02.00",
                },
            ),
            self.assertRaisesRegex(
                InsomniacError,
                "Resistance 2 requires version 01.00",
            ),
        ):
            detect_game_iso("wrong_version.iso")

    def test_rejects_unknown_iso_title(self):
        with (
            mock.patch(
                "insomniac_asset_io.games.registry.validate_game_iso",
                return_value={
                    "TITLE_ID": "BCUS00000",
                    "VERSION": "01.00",
                },
            ),
            self.assertRaisesRegex(
                InsomniacError,
                "TITLE_ID BCUS00000, which is not supported",
            ),
        ):
            detect_game_iso("unsupported.iso")

    def test_lists_nested_and_spaced_levels(self):
        with tempfile.TemporaryDirectory() as temporary:
            iso = Path(temporary) / "game.iso"
            iso.touch()
            listing = "\n".join(
                (
                    "PS3_GAME/USRDIR/packed/levels/lobby/level_cached.psarc",
                    "PS3_GAME/USRDIR/packed/levels/bay area/level_cached.psarc",
                    (
                        "PS3_GAME/USRDIR/packed/levels/chicxulub/chicxulub/"
                        "level_cached.psarc"
                    ),
                )
            )
            completed = subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=listing,
                stderr="",
            )
            with (
                mock.patch(
                    "insomniac_asset_io.core.iso._tar_executable",
                    return_value="tar",
                ),
                mock.patch(
                    "insomniac_asset_io.core.iso.subprocess.run",
                    return_value=completed,
                ),
            ):
                levels = list_resistance_2_levels(iso)

        self.assertEqual(
            levels,
            ("bay area", "chicxulub/chicxulub", "lobby"),
        )

    def test_refreshes_legacy_cache_then_reuses_verified_extraction(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "game.iso"
            iso.touch()
            cache = root / "cache"
            packed = (
                cache
                / "resistance_2"
                / "lobby"
                / "PS3_GAME"
                / "USRDIR"
                / "packed"
            )
            expected = (
                packed / "game" / "global_cached.psarc",
                packed / "game" / "global_uncached.psarc",
                packed / "levels" / "lobby" / "level_cached.psarc",
                packed / "levels" / "lobby" / "level_uncached.psarc",
            )
            for path in expected:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"legacy")

            def extract_members(_iso, outputs, *, game_label):
                self.assertEqual(game_label, "Resistance 2")
                self.assertEqual(set(outputs.values()), set(expected))
                for path in outputs.values():
                    path.write_bytes(b"verified")

            with mock.patch(
                "insomniac_asset_io.core.iso.extract_game_iso_members",
                side_effect=extract_members,
            ) as extract:
                result = prepare_resistance_2_level(
                    iso,
                    "lobby",
                    cache,
                )
                reused = prepare_resistance_2_level(
                    iso,
                    "lobby",
                    cache,
                )
            provenance_exists = (
                cache
                / "resistance_2"
                / "lobby"
                / ".insomniac-cache.json"
            ).is_file()

        self.assertEqual(reused, result)
        self.assertEqual(result, expected[2])
        self.assertEqual(extract.call_count, 1)
        self.assertTrue(provenance_exists)

    def test_refreshes_cache_when_iso_identity_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "game.iso"
            iso.write_bytes(b"first image")
            cache = root / "cache"
            extracted_generations = 0

            def extract_members(_iso, outputs, *, game_label):
                nonlocal extracted_generations
                extracted_generations += 1
                payload = f"generation {extracted_generations}".encode()
                for path in outputs.values():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(payload)

            with mock.patch(
                "insomniac_asset_io.core.iso.extract_game_iso_members",
                side_effect=extract_members,
            ) as extract:
                result = prepare_resistance_2_level(
                    iso,
                    "lobby",
                    cache,
                )
                iso.write_bytes(b"second, different image")
                prepare_resistance_2_level(iso, "lobby", cache)
            actual = result.read_bytes()

        self.assertEqual(extract.call_count, 2)
        self.assertEqual(actual, b"generation 2")

    def test_reuses_verified_global_archives_across_levels(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "game.iso"
            iso.write_bytes(b"same disc")
            cache = root / "cache"
            extracted_members: list[set[str]] = []

            def extract_members(_iso, outputs, *, game_label):
                self.assertEqual(game_label, "Resistance 3")
                extracted_members.append(set(outputs))
                for member, path in outputs.items():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(member.encode())

            with mock.patch(
                "insomniac_asset_io.core.iso.extract_game_iso_members",
                side_effect=extract_members,
            ):
                prepare_game_level(
                    iso,
                    "first",
                    cache,
                    cache_key="resistance_3",
                    game_label="Resistance 3",
                )
                prepare_game_level(
                    iso,
                    "second",
                    cache,
                    cache_key="resistance_3",
                    game_label="Resistance 3",
                )

            first_global = (
                cache
                / "resistance_3"
                / "first"
                / "PS3_GAME"
                / "USRDIR"
                / "packed"
                / "game"
                / "global_cached.psarc"
            )
            second_global = (
                cache
                / "resistance_3"
                / "second"
                / "PS3_GAME"
                / "USRDIR"
                / "packed"
                / "game"
                / "global_cached.psarc"
            )
            globals_are_linked = os.path.samefile(
                first_global,
                second_global,
            )

        self.assertEqual(len(extracted_members), 2)
        self.assertEqual(
            extracted_members[1],
            {
                "PS3_GAME/USRDIR/packed/levels/second/"
                "level_cached.psarc",
                "PS3_GAME/USRDIR/packed/levels/second/"
                "level_uncached.psarc",
            },
        )
        self.assertTrue(globals_are_linked)

    def test_prepares_only_requested_sibling_archives(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "game.iso"
            iso.write_bytes(b"same disc")
            cache = root / "cache"
            extracted_members: list[set[str]] = []

            def extract_members(_iso, outputs, *, game_label):
                self.assertEqual(game_label, "Resistance 2")
                extracted_members.append(set(outputs))
                for member, path in outputs.items():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(member.encode())

            dependency_metadata = {
                "schema_version": 1,
                "kind": "r2_texture_owners",
                "levels": ["owner_a", "owner_b"],
            }
            with mock.patch(
                "insomniac_asset_io.core.iso.extract_game_iso_members",
                side_effect=extract_members,
            ):
                prepare_game_level(
                    iso,
                    "selected",
                    cache,
                    cache_key="resistance_2",
                    game_label="Resistance 2",
                )
                prepare_game_level(
                    iso,
                    "selected",
                    cache,
                    cache_key="resistance_2",
                    game_label="Resistance 2",
                    sibling_levels=("owner_b", "owner_a"),
                    dependency_metadata=dependency_metadata,
                )

            provenance_path = (
                cache
                / "resistance_2"
                / "selected"
                / ".insomniac-cache.json"
            )
            provenance = json.loads(
                provenance_path.read_text(encoding="utf-8")
            )

        self.assertEqual(len(extracted_members), 2)
        self.assertEqual(
            extracted_members[1],
            {
                (
                    "PS3_GAME/USRDIR/packed/levels/owner_a/"
                    "level_cached.psarc"
                ),
                (
                    "PS3_GAME/USRDIR/packed/levels/owner_a/"
                    "level_uncached.psarc"
                ),
                (
                    "PS3_GAME/USRDIR/packed/levels/owner_b/"
                    "level_cached.psarc"
                ),
                (
                    "PS3_GAME/USRDIR/packed/levels/owner_b/"
                    "level_uncached.psarc"
                ),
            },
        )
        self.assertEqual(
            provenance["dependencies"],
            dependency_metadata,
        )
        self.assertEqual(len(provenance["resources"]), 8)

    def test_reuses_verified_sibling_archives_with_hardlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "game.iso"
            iso.write_bytes(b"same disc")
            cache = root / "cache"
            extracted_members: list[set[str]] = []

            def extract_members(_iso, outputs, *, game_label):
                extracted_members.append(set(outputs))
                for member, path in outputs.items():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(member.encode())

            with mock.patch(
                "insomniac_asset_io.core.iso.extract_game_iso_members",
                side_effect=extract_members,
            ):
                prepare_game_level(
                    iso,
                    "owner",
                    cache,
                    cache_key="resistance_2",
                    game_label="Resistance 2",
                )
                prepare_game_level(
                    iso,
                    "selected",
                    cache,
                    cache_key="resistance_2",
                    game_label="Resistance 2",
                )
                prepare_game_level(
                    iso,
                    "selected",
                    cache,
                    cache_key="resistance_2",
                    game_label="Resistance 2",
                    sibling_levels=("owner",),
                    dependency_metadata={
                        "schema_version": 1,
                        "kind": "r2_texture_owners",
                        "levels": ["owner"],
                    },
                )

            owner = (
                cache
                / "resistance_2"
                / "owner"
                / "PS3_GAME"
                / "USRDIR"
                / "packed"
                / "levels"
                / "owner"
                / "level_cached.psarc"
            )
            linked = (
                cache
                / "resistance_2"
                / "selected"
                / "PS3_GAME"
                / "USRDIR"
                / "packed"
                / "levels"
                / "owner"
                / "level_cached.psarc"
            )
            siblings_are_linked = os.path.samefile(owner, linked)

        self.assertEqual(len(extracted_members), 2)
        self.assertEqual(
            extracted_members[1],
            {
                (
                    "PS3_GAME/USRDIR/packed/levels/selected/"
                    "level_cached.psarc"
                ),
                (
                    "PS3_GAME/USRDIR/packed/levels/selected/"
                    "level_uncached.psarc"
                ),
            },
        )
        self.assertTrue(siblings_are_linked)

    def test_refreshes_cache_with_wrong_title_provenance(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "game.iso"
            iso.touch()
            cache = root / "cache"

            def extract_members(_iso, outputs, *, game_label):
                for path in outputs.values():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()

            with (
                mock.patch(
                    "insomniac_asset_io.core.iso.validate_game_iso",
                    return_value={
                        "TITLE_ID": "BCUS98120",
                        "VERSION": "01.00",
                    },
                ),
                mock.patch(
                    "insomniac_asset_io.core.iso.extract_game_iso_members",
                    side_effect=extract_members,
                ) as extract,
            ):
                prepare_game_level(
                    iso,
                    "lobby",
                    cache,
                    cache_key="resistance_2",
                    game_label="Resistance 2",
                    expected_title_id="BCUS98120",
                    expected_version="01.00",
                )
                adapter = GAME_ADAPTERS["RESISTANCE_2"]
                self.assertTrue(adapter.is_level_cached(cache, "lobby"))
                provenance = (
                    cache
                    / "resistance_2"
                    / "lobby"
                    / ".insomniac-cache.json"
                )
                values = json.loads(provenance.read_text(encoding="utf-8"))
                values["source"]["title_id"] = "BCUS98176"
                provenance.write_text(
                    json.dumps(values),
                    encoding="utf-8",
                )
                self.assertFalse(adapter.is_level_cached(cache, "lobby"))
                prepare_game_level(
                    iso,
                    "lobby",
                    cache,
                    cache_key="resistance_2",
                    game_label="Resistance 2",
                    expected_title_id="BCUS98120",
                    expected_version="01.00",
                )
                self.assertTrue(adapter.is_level_cached(cache, "lobby"))

        self.assertEqual(extract.call_count, 2)

    def test_interrupted_refresh_is_not_trusted_afterwards(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "game.iso"
            cache = root / "cache"
            state = {"payload": b"first", "fail_after": None}

            def extract_members(_iso, outputs, *, game_label):
                for index, path in enumerate(outputs.values()):
                    if index == state["fail_after"]:
                        raise InsomniacError("synthetic interruption")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(state["payload"])

            with mock.patch(
                "insomniac_asset_io.core.iso.extract_game_iso_members",
                side_effect=extract_members,
            ):
                iso.write_bytes(b"first image")
                level = prepare_resistance_2_level(iso, "lobby", cache)
                first_stat = iso.stat()

                iso.write_bytes(b"second, different image")
                state.update(payload=b"second", fail_after=1)
                with self.assertRaisesRegex(
                    InsomniacError,
                    "synthetic interruption",
                ):
                    prepare_resistance_2_level(iso, "lobby", cache)

                # Selecting the first ISO again must not reuse the mixture.
                iso.write_bytes(b"first image")
                os.utime(
                    iso,
                    ns=(first_stat.st_atime_ns, first_stat.st_mtime_ns),
                )
                state.update(payload=b"first", fail_after=None)
                prepare_resistance_2_level(iso, "lobby", cache)
                contents = {
                    path.read_bytes()
                    for path in cache.rglob("*.psarc")
                }
                self.assertTrue(level.is_file())

        self.assertEqual(contents, {b"first"})

    def test_rejects_level_names_that_leave_the_cache(self):
        with tempfile.TemporaryDirectory() as temporary:
            for name in (
                "",
                "/lobby",
                "..",
                "../lobby",
                "C:",
                "C:/lobby",
                "maps/D:",
                "maps/.. ",
                "maps/...",
                "lobby.",
                "lobby*",
                "lobby\x01",
            ):
                with (
                    self.subTest(name=name),
                    self.assertRaisesRegex(InsomniacError, "level name"),
                ):
                    game_level_cache_root(
                        temporary,
                        name,
                        cache_key="resistance_2",
                        game_label="Resistance 2",
                    )

            for name in ("bay area", "chicxulub/chicxulub", "level20"):
                with self.subTest(name=name):
                    root = game_level_cache_root(
                        temporary,
                        name,
                        cache_key="resistance_2",
                        game_label="Resistance 2",
                    )
                    self.assertTrue(
                        root.is_relative_to(
                            Path(temporary) / "resistance_2"
                        )
                    )

    def test_failed_refresh_does_not_write_cache_provenance(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "game.iso"
            iso.touch()
            cache = root / "cache"
            provenance = (
                cache
                / "resistance_2"
                / "lobby"
                / ".insomniac-cache.json"
            )

            with (
                mock.patch(
                    "insomniac_asset_io.core.iso.extract_game_iso_members",
                    side_effect=InsomniacError("synthetic extraction failure"),
                ),
                self.assertRaisesRegex(
                    InsomniacError,
                    "synthetic extraction failure",
                ),
            ):
                prepare_resistance_2_level(iso, "lobby", cache)
            provenance_exists = provenance.exists()

        self.assertFalse(provenance_exists)

    def test_resolves_only_iso_sources_through_extraction(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "game.dec.iso"
            psarc = root / "level_cached.psarc"
            prepared = root / "prepared" / "level_cached.psarc"
            with mock.patch(
                "insomniac_asset_io.core.iso.prepare_resistance_2_level",
                return_value=prepared,
            ) as prepare:
                self.assertEqual(
                    resolve_resistance_2_source(iso, "lobby", root),
                    prepared,
                )
                self.assertEqual(
                    resolve_resistance_2_source(psarc, "lobby", root),
                    psarc,
                )

        prepare.assert_called_once_with(iso, "lobby", root)

    def test_resolves_single_iso_inside_source_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "disc"
            source.mkdir()
            iso = source / "Resistance 2.dec.iso"
            iso.touch()
            prepared = root / "prepared" / "level_cached.psarc"
            with mock.patch(
                "insomniac_asset_io.core.iso.prepare_resistance_2_level",
                return_value=prepared,
            ) as prepare:
                result = resolve_resistance_2_source(
                    source,
                    "lobby",
                    root,
                )

        self.assertEqual(result, prepared)
        prepare.assert_called_once_with(iso, "lobby", root)

    def test_rejects_source_directory_with_multiple_isos(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            (source / "disc-1.iso").touch()
            (source / "disc-2.iso").touch()

            with self.assertRaisesRegex(
                InsomniacError,
                "contains multiple ISO files",
            ):
                find_resistance_2_iso(source)

    def test_reads_and_extracts_iso9660_members_without_tar(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "resistance_3.iso"
            expected = _minimal_game_iso(iso)
            output = root / "level_cached.psarc"

            with mock.patch(
                "insomniac_asset_io.core.iso.subprocess.run",
                side_effect=AssertionError("tar fallback was used"),
            ):
                levels = list_resistance_3_levels(iso)
                extract_game_iso_member(
                    iso,
                    (
                        "PS3_GAME/USRDIR/packed/levels/lobby/"
                        "level_cached.psarc"
                    ),
                    output,
                    game_label="Resistance 3",
                )
                actual = output.read_bytes()

        self.assertEqual(levels, ("lobby",))
        self.assertEqual(actual, expected)

    def test_unwritable_output_is_not_retried_with_tar(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "game.iso"
            _minimal_game_iso(iso)
            output = root / "out" / "level.bin"
            # A folder in the way fails like a file that another program holds.
            output.mkdir(parents=True)
            with (
                mock.patch.object(iso_module.subprocess, "run") as run,
                self.assertRaisesRegex(InsomniacError, "Could not write"),
            ):
                extract_game_iso_member(
                    iso,
                    (
                        "PS3_GAME/USRDIR/packed/levels/lobby/"
                        "level_cached.psarc"
                    ),
                    output,
                    game_label="Test Game",
                )
            leftovers = [
                path.name for path in output.parent.iterdir() if path != output
            ]

        run.assert_not_called()
        self.assertEqual(leftovers, [])

    def test_tar_timeout_is_reported_with_the_reader_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            iso = Path(temporary) / "game.iso"
            iso.write_bytes(b"not an image")
            with (
                mock.patch.object(
                    iso_module,
                    "_tar_executable",
                    return_value="tar",
                ),
                mock.patch.object(
                    iso_module.subprocess,
                    "run",
                    side_effect=subprocess.TimeoutExpired("tar", 1),
                ),
            ):
                with self.assertRaisesRegex(InsomniacError, "tar did not"):
                    list_resistance_2_levels(iso)
                with self.assertRaisesRegex(InsomniacError, "tar did not"):
                    extract_game_iso_member(
                        iso,
                        "PS3_GAME/PARAM.SFO",
                        Path(temporary) / "PARAM.SFO",
                        game_label="Test Game",
                    )

    @unittest.skipUnless(os.name == "nt", "Windows ships its own tar")
    def test_windows_uses_only_the_system_tar(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "tar.exe").write_bytes(b"")
            environment = {"PATH": str(root), "SystemRoot": str(root)}
            with mock.patch.dict(os.environ, environment):
                with self.assertRaisesRegex(InsomniacError, "No tar"):
                    iso_module._tar_executable()
                system_tar = root / "System32" / "tar.exe"
                system_tar.parent.mkdir()
                system_tar.write_bytes(b"")
                self.assertEqual(
                    iso_module._tar_executable(),
                    str(system_tar),
                )

    def test_extraction_removes_only_abandoned_partial_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "game.iso"
            iso.touch()
            level = root / "cache" / "resistance_2" / "lobby"
            level.mkdir(parents=True)
            abandoned = level / ".level_cached.psarc.ab3_xy9z.tmp"
            running = level / ".level_cached.psarc.cd4_xy9z.tmp"
            unrelated = level / ".notes.tmp"
            for path in (abandoned, running, unrelated):
                path.write_bytes(b"partial")
            day_ago = running.stat().st_mtime - 24 * 60 * 60
            os.utime(abandoned, (day_ago, day_ago))
            os.utime(unrelated, (day_ago, day_ago))

            def extract_members(_iso, outputs, *, game_label):
                for path in outputs.values():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"level")

            with mock.patch.object(
                iso_module,
                "extract_game_iso_members",
                side_effect=extract_members,
            ):
                prepare_resistance_2_level(iso, "lobby", root / "cache")

            self.assertFalse(abandoned.exists())
            self.assertTrue(running.exists())
            self.assertTrue(unrelated.exists())

    def test_rejects_an_oversized_directory_before_reading_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            iso = Path(temporary) / "game.iso"
            _minimal_game_iso(iso)
            with (
                mock.patch.object(iso_module, "_MAX_DIRECTORY_SIZE", 1024),
                mock.patch.object(
                    iso_module._Iso9660Image,
                    "_read_extents",
                ) as read,
                self.assertRaisesRegex(InsomniacError, "limit is 1024"),
                iso_module._Iso9660Image(iso),
            ):
                pass

        read.assert_not_called()

    def test_extracts_selected_level_from_multi_extent_container_psarc(self):
        resources = {
            "packed/levels/level20/ps3levelmain.dat": b"main metadata",
            "packed/levels/level20/ps3levelverts.dat": b"vertex payload",
            "packed/levels/level20/ps3debug.dat": b"not requested",
        }
        archive = _psarc(resources)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "resistance_fom.iso"
            cache = root / "cache"
            _container_game_iso(iso, archive)

            with mock.patch(
                "insomniac_asset_io.core.iso.subprocess.run",
                side_effect=AssertionError("tar fallback was used"),
            ):
                levels = list_game_levels(
                    iso,
                    game_label="Resistance: Fall of Man",
                    level_marker="ps3levelmain.dat",
                    container_member="PS3_GAME/USRDIR/GAME.PSARC",
                )
                level_directory = prepare_game_level(
                    iso,
                    "level20",
                    cache,
                    cache_key="resistance_fom",
                    game_label="Resistance: Fall of Man",
                    level_archives=(
                        "ps3levelmain.dat",
                        "ps3levelverts.dat",
                    ),
                    global_archives=(),
                    primary_resource=None,
                    container_member="PS3_GAME/USRDIR/GAME.PSARC",
                )

            self.assertEqual(levels, ("level20",))
            self.assertTrue(level_directory.is_dir())
            self.assertEqual(
                (level_directory / "ps3levelmain.dat").read_bytes(),
                resources[
                    "packed/levels/level20/ps3levelmain.dat"
                ],
            )
            self.assertEqual(
                (level_directory / "ps3levelverts.dat").read_bytes(),
                resources[
                    "packed/levels/level20/ps3levelverts.dat"
                ],
            )
            self.assertFalse(
                (level_directory / "ps3debug.dat").exists()
            )


if __name__ == "__main__":
    unittest.main()
