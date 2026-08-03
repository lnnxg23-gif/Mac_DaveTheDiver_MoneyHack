import unittest

from dave_gold_mac import decode_save_bytes, encode_save_data, read_gold


class SaveCodecTests(unittest.TestCase):
    def test_round_trip_and_gold_read(self):
        payload = {
            "PlayerInfo": {"m_Gold": 12345, "m_Bei": 7},
            "SNSInfo": {"m_Follow_Count": 42},
        }
        encoded = encode_save_data(payload)
        self.assertEqual(decode_save_bytes(encoded), payload)
        self.assertEqual(read_gold(decode_save_bytes(encoded)), 12345)


if __name__ == "__main__":
    unittest.main()
