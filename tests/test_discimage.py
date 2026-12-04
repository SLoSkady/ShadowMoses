import struct
import unittest

from shadowmoses.discimage import MIN_SECTORS, SECTOR, build_iso, read_label, readme_text


class DiscImageTests(unittest.TestCase):
    def test_label_and_size(self):
        image = build_iso("mgs1_disc2", {"README.TXT": b"hello"})
        self.assertEqual(read_label(image), "MGS1_DISC2")
        self.assertEqual(len(image), MIN_SECTORS * SECTOR)
        self.assertEqual(image[16 * SECTOR + 1:16 * SECTOR + 6], b"CD001")
        self.assertEqual(image[17 * SECTOR], 0xFF)  # конец списка описателей тома
        volume_size = struct.unpack("<I", image[16 * SECTOR + 80:16 * SECTOR + 84])[0]
        self.assertEqual(volume_size, MIN_SECTORS)

    def test_file_is_in_root_directory(self):
        data = readme_text("Metal Gear Solid 2", "MGS2")
        image = build_iso("MGS2", {"README.TXT": data})
        root = image[20 * SECTOR:21 * SECTOR]
        position = root.find(b"README.TXT;1")
        self.assertGreater(position, 0)
        record = root[position - 33:]
        lba = struct.unpack("<I", record[2:6])[0]
        size = struct.unpack("<I", record[10:14])[0]
        self.assertEqual(image[lba * SECTOR:lba * SECTOR + size], data)

    def test_bad_labels_are_rejected(self):
        for label in ("", "МГС", "MGS 2", "X" * 33):
            with self.assertRaises(ValueError):
                build_iso(label, {})


if __name__ == "__main__":
    unittest.main()
