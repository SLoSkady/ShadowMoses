import ctypes
import unittest

from shadowmoses.autoplay import (
    ALLOW_AUTOPLAY, E_NOINTERFACE, IID_IQueryCancelAutoPlay, IID_IUnknown, QUERY_INTERFACE, S_FALSE, S_OK,
    GUID, AutoPlayBlocker, _call,
)
from tests import console_is_open


class AutoPlayBlockerTests(unittest.TestCase):
    """Вызываем методы COM-объекта так же, как их вызвал бы Проводник: через таблицу методов."""

    def setUp(self):
        self.asked = []

        def should_cancel(path, label):
            self.asked.append((path, label))
            return label == "MGS2"

        self.blocker = AutoPlayBlocker(should_cancel)
        self.this = ctypes.c_void_p(self.blocker.this)

    def query(self, iid):
        out = ctypes.c_void_p()
        hr = _call(self.this, (0, QUERY_INTERFACE), ctypes.byref(iid), ctypes.byref(out))
        return hr, out.value

    def test_query_interface(self):
        self.assertEqual(self.query(IID_IUnknown), (S_OK, self.blocker.this))
        self.assertEqual(self.query(IID_IQueryCancelAutoPlay), (S_OK, self.blocker.this))
        self.assertEqual(self.query(GUID.parse("{00000003-0000-0000-C000-000000000046}")), (E_NOINTERFACE, None))

    def test_only_console_discs_are_blocked(self):
        allow = (3, ALLOW_AUTOPLAY)
        self.assertEqual(_call(self.this, allow, "E:\\", 0x10, "MGS2", 1234), S_FALSE)
        self.assertEqual(_call(self.this, allow, "E:\\", 0x10, "MOVIE_DVD", 1234), S_OK)
        self.assertEqual(self.asked, [("E:\\", "MGS2"), ("E:\\", "MOVIE_DVD")])

    def test_errors_do_not_block(self):
        blocker = AutoPlayBlocker(lambda path, label: 1 / 0)
        self.assertEqual(_call(ctypes.c_void_p(blocker.this), (3, ALLOW_AUTOPLAY), "E:\\", 0, "X", 0), S_OK)

    def test_register_and_revoke(self):
        if console_is_open():
            self.skipTest("открыта программа консоли: запрет автозапуска уже за ней")
        self.assertTrue(self.blocker.start())
        self.blocker.stop()
        self.blocker.stop()  # второй раз ничего не ломает


if __name__ == "__main__":
    unittest.main()
