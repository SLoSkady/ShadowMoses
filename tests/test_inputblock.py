import unittest

from shadowmoses import inputblock as ib


class ShouldBlockTests(unittest.TestCase):
    def test_rules(self):
        self.assertTrue(ib.should_block(0x0D, 0))                    # Enter — в меню, не в окно под ним
        self.assertFalse(ib.should_block(ib.VK_F23, 0))              # RESET — горячая клавиша программы
        self.assertFalse(ib.should_block(0x7D, ib.LLKHF_INJECTED))   # F14 от самой программы
        self.assertTrue(ib.should_block(0x09, ib.LLKHF_ALTDOWN))     # Alt+Tab — в меню не работает
        self.assertTrue(ib.should_block(0x73, ib.LLKHF_ALTDOWN))     # Alt+F4 — не закроет игру под меню
        self.assertTrue(ib.should_block(ib.VK_LWIN, 0))              # клавиша Windows

    def test_start_stop(self):
        block = ib.KeyboardBlock()
        block.start()
        self.assertTrue(block.active)
        self.assertFalse(block.is_down(0x0D))
        block.stop()
        self.assertFalse(block.active)
        block.stop()  # повторно — без ошибок

    def test_hook_swallows_and_remembers(self):
        import ctypes
        block = ib.KeyboardBlock()
        enter = ib.KBDLLHOOKSTRUCT(0x0D, 0, 0, 0, 0)
        self.assertEqual(block._hook(0, ib.WM_KEYDOWN, ctypes.addressof(enter)), 1)   # проглочена
        self.assertTrue(block.is_down(0x0D))                                          # но меню её видит
        block._hook(0, ib.WM_KEYUP, ctypes.addressof(enter))
        self.assertFalse(block.is_down(0x0D))
        f23 = ib.KBDLLHOOKSTRUCT(ib.VK_F23, 0, 0, 0, 0)
        self.assertNotEqual(block._hook(0, ib.WM_KEYDOWN, ctypes.addressof(f23)), 1)  # RESET проходит
        self.assertFalse(block.is_down(ib.VK_F23))

    def test_release_of_key_pressed_before_menu_passes(self):
        # Alt зажали до меню, отпустили при меню: отпускание должно дойти до Windows, иначе Alt «залипает»
        # и RESET (F23) приходит как Alt + F23 — горячая клавиша не срабатывает
        import ctypes
        block = ib.KeyboardBlock()
        alt = ib.KBDLLHOOKSTRUCT(0x12, 0, 0x80, 0, 0)
        self.assertNotEqual(block._hook(0, ib.WM_SYSKEYUP, ctypes.addressof(alt)), 1)
        # а нажатое при меню — глотается целиком, и нажатие, и отпускание
        self.assertEqual(block._hook(0, ib.WM_SYSKEYDOWN, ctypes.addressof(alt)), 1)
        self.assertEqual(block._hook(0, ib.WM_SYSKEYUP, ctypes.addressof(alt)), 1)


if __name__ == "__main__":
    unittest.main()
