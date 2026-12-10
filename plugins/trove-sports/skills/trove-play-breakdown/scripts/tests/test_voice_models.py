"""Voice model downloads: confirmation, chosen folder, checksums, registry reuse. No network."""
from __future__ import annotations

import hashlib
import io
import json
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

from playbreak import voice, voice_models
from playbreak.config import ConfigError, Project


def _tarball(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:bz2") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class VoiceModelTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.drive = self.root / "other drive"
        self.drive.mkdir()
        self.served: dict[str, bytes] = {}
        self.requests: list[str] = []
        env = patch.dict(os.environ, {"PLAYBREAK_CONFIG": str(self.root / "config" / "voice-models.json")})
        net = patch.object(voice_models, "_open", side_effect=self.fake_open)
        quiet = patch("builtins.print")
        for patcher in (env, net, quiet):
            patcher.start()
            self.addCleanup(patcher.stop)

    def fake_open(self, url: str):
        self.requests.append(url)
        if url not in self.served:
            raise OSError(f"unexpected request {url}")
        return io.BytesIO(self.served[url])

    def kokoro_archive(self, payload: bytes = b"weights") -> dict:
        data = _tarball({"kokoro-int8-multi-lang-v1_1/model.int8.onnx": payload})
        entry = {**voice_models.CATALOG["kokoro"], "url": "https://example.test/kokoro.tar.bz2",
                 "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        self.served[entry["url"]] = data
        return entry

    def complete_when(self, name: str):
        """Treat a folder as a complete model when it holds `name` (the real checks need GBs)."""
        def check(path: Path) -> None:
            if not (path / name).is_file():
                raise ConfigError("incomplete")
        return patch.dict(voice_models._CHECKS, {"kokoro": check, "mlx": check})

    def test_without_yes_nothing_is_downloaded_or_created(self) -> None:
        with patch.dict(voice_models.CATALOG, {"kokoro": self.kokoro_archive()}), self.complete_when("model.int8.onnx"):
            self.assertIsNone(voice_models.prepare("kokoro", self.drive / "models", confirmed=False))
        self.assertEqual(self.requests, [])
        self.assertFalse((self.drive / "models").exists())
        self.assertIsNone(voice_models.registered("kokoro"))

    def test_confirmed_download_lands_in_the_chosen_folder_and_is_reused(self) -> None:
        with patch.dict(voice_models.CATALOG, {"kokoro": self.kokoro_archive()}), self.complete_when("model.int8.onnx"):
            dest = voice_models.prepare("kokoro", self.drive / "models", confirmed=True)
            self.assertEqual(dest, self.drive / "models" / "kokoro-int8-multi-lang-v1_1")
            self.assertEqual((dest / "model.int8.onnx").read_bytes(), b"weights")
            self.assertEqual(sorted(p.name for p in dest.parent.iterdir()), [dest.name], "staging is removed")
            self.assertEqual(voice_models.registered("kokoro"), dest)
            self.requests.clear()
            self.assertEqual(voice_models.prepare("kokoro", self.drive / "models", confirmed=False), dest)
            self.assertEqual(self.requests, [], "a complete folder is reused without network")

    def test_existing_model_folder_is_registered_for_later_jobs(self) -> None:
        folder = self.drive / "my kokoro"
        folder.mkdir()
        (folder / "model.int8.onnx").write_bytes(b"x")
        with self.complete_when("model.int8.onnx"):
            self.assertEqual(voice_models.prepare("kokoro", folder, confirmed=False), folder)
        job = self.root / "job"
        job.mkdir()
        (job / "project.yaml").write_text(yaml.safe_dump({"source": "s.mp4", "language": "en"}), encoding="utf-8")
        self.assertEqual(voice._model_dir(Project(job), "kokoro"), folder)

    def test_unregistered_model_asks_for_a_folder_and_unplugged_drive_is_named(self) -> None:
        job = self.root / "job"
        job.mkdir()
        (job / "project.yaml").write_text(yaml.safe_dump({"source": "s.mp4", "language": "en"}), encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "Ask the user.*--dir"):
            voice._model_dir(Project(job), "mlx")
        voice_models.register("mlx", self.root / "unplugged" / "qwen")
        with self.assertRaisesRegex(ConfigError, "drive"):
            voice._model_dir(Project(job), "mlx")

    def test_checksum_mismatch_installs_nothing(self) -> None:
        entry = self.kokoro_archive()
        entry["sha256"] = "0" * 64
        with patch.dict(voice_models.CATALOG, {"kokoro": entry}), self.complete_when("model.int8.onnx"), \
                self.assertRaisesRegex(ConfigError, "checksum"):
            voice_models.prepare("kokoro", self.drive, confirmed=True)
        self.assertFalse((self.drive / "kokoro-int8-multi-lang-v1_1").exists())
        self.assertIsNone(voice_models.registered("kokoro"))

    def test_missing_drive_and_full_disk_stop_before_download(self) -> None:
        with self.assertRaisesRegex(ConfigError, "drive connected"):
            voice_models.prepare("mlx", self.root / "Volumes" / "Gone" / "models", confirmed=True)
        with patch.object(voice_models.shutil, "disk_usage", return_value=SimpleNamespace(free=1000)), \
                self.assertRaisesRegex(ConfigError, "another drive"):
            voice_models.prepare("mlx", self.drive, confirmed=True)
        self.assertEqual(self.requests, [])

    def test_hub_snapshot_files_are_verified_and_unsafe_names_refused(self) -> None:
        small, big = b'{"model_type": "qwen3_tts"}', b"tensor bytes"
        entry = {**voice_models.CATALOG["mlx"], "bytes": 100}
        base = f"https://huggingface.co/{entry['repo']}"
        listing = f"https://huggingface.co/api/models/{entry['repo']}/revision/{entry['revision']}?blobs=true"
        siblings = [{"rfilename": ".gitattributes", "size": 1, "blobId": "x"},
                    {"rfilename": "config.json", "size": len(small),
                     "blobId": hashlib.sha1(b"blob %d\0" % len(small) + small).hexdigest()},
                    {"rfilename": "speech_tokenizer/model.safetensors", "size": 134,
                     "lfs": {"sha256": hashlib.sha256(big).hexdigest(), "size": len(big)}}]
        self.served.update({listing: json.dumps({"siblings": siblings}).encode(),
                            f"{base}/resolve/{entry['revision']}/config.json": small,
                            f"{base}/resolve/{entry['revision']}/speech_tokenizer/model.safetensors": big})
        with patch.dict(voice_models.CATALOG, {"mlx": entry}), self.complete_when("config.json"):
            dest = voice_models.prepare("mlx", self.drive, confirmed=True)
            self.assertEqual((dest / "speech_tokenizer" / "model.safetensors").read_bytes(), big)
            self.assertFalse((dest / ".gitattributes").exists())
            siblings.append({"rfilename": "../escape", "size": 1, "blobId": "x"})
            self.served[listing] = json.dumps({"siblings": siblings}).encode()
            with self.assertRaisesRegex(ConfigError, "unsafe"):
                voice_models.prepare("mlx", self.root / "second", confirmed=True)
        self.assertFalse((self.root / "escape").exists())


if __name__ == "__main__":
    unittest.main()
