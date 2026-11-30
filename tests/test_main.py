import unittest

from src.main import build_services

DEVICE_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


class MainTests(unittest.TestCase):
    def test_build_services_wiring(self):
        discovery, listener = build_services(
            device_id=DEVICE_ID, device_name="Test PC", tcp_port=38471
        )
        self.assertEqual(discovery.device_id, DEVICE_ID)
        self.assertEqual(discovery.device_name, "Test PC")
        self.assertEqual(discovery.tcp_port, 38471)
        self.assertEqual(listener.port, 38471)


if __name__ == "__main__":
    unittest.main()
