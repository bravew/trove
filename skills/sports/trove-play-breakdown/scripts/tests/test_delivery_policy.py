import unittest
from unittest import mock

from playbreak import media

UHD = (3840, 2160)


def report(encoders=(), libx265=True, libx264=True):
    return {"encoders": list(encoders), "libx265": libx265, "libx264": libx264, "decode": None}


def value(args, flag):
    return args[args.index(flag) + 1]


class EncoderChoiceTests(unittest.TestCase):
    def choices(self, rep, *args):
        with mock.patch.object(media, "hw_report", return_value=rep):
            return media.encoder_choices(*args)

    def test_default_is_hevc_then_h264(self):
        rep = report(["h264_videotoolbox", "hevc_videotoolbox"])
        self.assertEqual(self.choices(rep), ["hevc_videotoolbox", "libx265", "h264_videotoolbox", "libx264"])

    def test_default_without_any_hevc_encoder_uses_h264(self):
        self.assertEqual(self.choices(report(libx265=False)), ["libx264"])
        self.assertEqual(self.choices(report(["h264_nvenc"], libx265=False, libx264=False)), ["h264_nvenc"])

    def test_explicit_codec_and_encoder_are_kept(self):
        rep = report(["h264_videotoolbox", "hevc_videotoolbox"])
        self.assertEqual(self.choices(rep, "auto", "h264"), ["h264_videotoolbox", "libx264"])
        self.assertEqual(self.choices(rep, "auto", "hevc"), ["hevc_videotoolbox", "libx265"])
        self.assertEqual(self.choices(rep, "libx264"), ["libx264"])


class EncoderArgTests(unittest.TestCase):
    def test_videotoolbox_hevc_uses_the_balanced_target(self):
        with mock.patch.object(media, "vt_options", return_value=["-prio_speed", "1"]):
            args = media.encoder_args("hevc_videotoolbox", *UHD, 30)
            enlarged = media.encoder_args("hevc_videotoolbox", *UHD, 30, upscale=True)
            draft = media.encoder_args("hevc_videotoolbox", *UHD, 30, "draft")
        self.assertEqual((value(args, "-b:v"), value(args, "-tag:v"), value(args, "-prio_speed")),
                         ("20.0M", "hvc1", "1"))
        self.assertEqual(value(enlarged, "-b:v"), "24.0M")
        self.assertEqual(value(draft, "-b:v"), "9.0M")

    def test_quality_driven_hevc_is_capped(self):
        for enc, level in (("libx265", "-crf"), ("hevc_nvenc", "-cq")):
            args = media.encoder_args(enc, *UHD, 30)
            self.assertIn(level, args)
            self.assertEqual(value(args, "-maxrate"), "30.0M")

    def test_h264_follows_its_own_balanced_target(self):
        self.assertEqual(value(media.encoder_args("h264_videotoolbox", *UHD, 30), "-b:v"), "30.0M")
        self.assertEqual(value(media.encoder_args("h264_videotoolbox", 1920, 1080, 30), "-b:v"), "11.0M")
        for enc in ("libx264", "h264_nvenc"):
            self.assertEqual(value(media.encoder_args(enc, *UHD, 30), "-maxrate"), "45.0M")

    def test_amf_qsv_and_vaapi_aim_at_the_target(self):
        for codec, mbps in (("h264", "30.0M"), ("hevc", "20.0M")):
            for family in ("amf", "qsv", "vaapi"):
                args = media.encoder_args(f"{codec}_{family}", *UHD, 30)
                self.assertEqual(value(args, "-b:v"), mbps)
                self.assertEqual("-tag:v" in args, codec == "hevc")


class DetectionTests(unittest.TestCase):
    def report(self, system, accels, broken=()):
        encoders = " ".join(f"{c}_{f}" for c in ("h264", "hevc") for f in ("nvenc", "qsv", "amf", "vaapi"))

        def run(cmd, **kwargs):
            out = "\n".join(accels) if "-hwaccels" in cmd else f" {encoders} libx264 libx265 "
            return mock.Mock(stdout=out)

        def ok(cmd):
            return not any(name in part for part in cmd for name in broken)

        media.hw_report.cache_clear()
        self.addCleanup(media.hw_report.cache_clear)
        with mock.patch.object(media, "need"), mock.patch.object(media.subprocess, "run", side_effect=run), \
                mock.patch.object(media, "_ok", side_effect=ok), \
                mock.patch.object(media.platform, "system", return_value=system):
            return media.hw_report()

    def test_windows_amd_uses_d3d11va_and_amf(self):
        rep = self.report("Windows", ["cuda", "qsv", "d3d11va"], broken=("cuda", "nvenc", "qsv"))
        self.assertEqual(rep["decode"], "d3d11va")
        self.assertEqual(rep["encoders"], ["h264_amf", "hevc_amf"])

    def test_no_working_device_means_software(self):
        rep = self.report("Windows", ["cuda", "d3d11va"], broken=("cuda", "d3d11va", "nvenc", "qsv", "amf"))
        self.assertEqual((rep["decode"], rep["encoders"]), (None, []))

    def test_linux_has_no_windows_families(self):
        rep = self.report("Linux", ["vaapi", "d3d11va"], broken=("nvenc", "qsv"))
        self.assertEqual(rep["decode"], "vaapi")
        self.assertEqual(rep["encoders"], ["h264_vaapi", "hevc_vaapi"])


if __name__ == "__main__":
    unittest.main()
