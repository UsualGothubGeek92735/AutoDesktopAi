import unittest

from hardware_profile import (
    BYTES_PER_MIB,
    HardwareProfile,
    build_hardware_profile,
    parse_linux_meminfo,
    recommended_model,
)


class HardwareProfileTests(unittest.TestCase):
    def test_linux_meminfo_parser_reads_total_memory(self):
        self.assertEqual(
            parse_linux_meminfo("MemFree: 100 kB\nMemTotal: 16384 kB\n"),
            16_384 * 1024,
        )
        self.assertIsNone(parse_linux_meminfo("MemFree: 100 kB\n"))
        self.assertIsNone(parse_linux_meminfo("MemTotal: invalid kB\n"))

    def test_recommended_model_uses_the_lower_memory_or_cpu_tier(self):
        profiles = [
            (4_095, 2, "qwen2.5:0.5b"),
            (6_144, 4, "qwen2.5:1.5b"),
            (12_288, 8, "qwen2.5:3b"),
            (24_576, 16, "qwen2.5:7b"),
            (32_768, 4, "qwen2.5:1.5b"),
            (32_768, 2, "qwen2.5:0.5b"),
        ]
        for memory_mib, logical_cores, expected in profiles:
            with self.subTest(memory_mib=memory_mib, logical_cores=logical_cores):
                profile = HardwareProfile(
                    memory_mib=memory_mib,
                    logical_cores=logical_cores,
                    memory_detected=True,
                    logical_cores_detected=True,
                )
                self.assertEqual(recommended_model(profile), expected)

    def test_detection_fallback_matches_the_app_profile(self):
        profile = build_hardware_profile(None, None)
        self.assertEqual(profile.memory_mib, 8 * 1024)
        self.assertEqual(profile.logical_cores, 4)
        self.assertFalse(profile.memory_detected)
        self.assertFalse(profile.logical_cores_detected)
        self.assertEqual(recommended_model(profile), "qwen2.5:1.5b")

    def test_memory_is_reported_in_mib_and_cores_are_kept(self):
        profile = build_hardware_profile(16 * 1024 * BYTES_PER_MIB, 8)
        self.assertEqual(profile.memory_mib, 16 * 1024)
        self.assertEqual(profile.logical_cores, 8)
        self.assertTrue(profile.memory_detected)
        self.assertTrue(profile.logical_cores_detected)


if __name__ == "__main__":
    unittest.main()
