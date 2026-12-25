// RESET button for the console on an ESP32-S3 board.
//
// The board is connected over its native USB port (on DevKitC-1: the port marked "USB", not "UART")
// as a USB keyboard and "presses" F23 when the RESET button is pressed. F23 does not exist on normal
// keyboards; Shadow Moses listens for it and closes the game (same as SELECT + START on a gamepad).
//
// The button can be either:
//   - the board's own BOOT button (GPIO0), pressed by the plastic RESET button of the case, or
//   - any external push button wired between GPIO4 and GND (for boards that do not fit behind
//     the RESET button, e.g. DevKitC-1: the board lies elsewhere, a small button sits behind RESET).
// Both work at the same time.
//
// The built-in RGB LED (WS2812) glows dim green while the console is on and flashes white on a press.
// Its pin depends on the board: DevKitC-1 v1.0 and SuperMini = GPIO48, DevKitC-1 v1.1 = GPIO38,
// Waveshare ESP32-S3-Zero = GPIO21. By default the colour is sent to 48 and 38 (both DevKitC-1
// revisions; on the other revision that pin is simply unused). Override with -DLED_PINS="{21}".
//
// Build (USB-OTG/TinyUSB mode is required for the keyboard):
//   arduino-cli compile --fqbn esp32:esp32:esp32s3:USBMode=default --output-dir build .
// Flash: hold BOOT, plug the "USB" port into the PC, release BOOT (download mode), then
//   arduino-cli upload -p COMx --fqbn esp32:esp32:esp32s3:USBMode=default --input-dir build .

#include "USB.h"
#include "USBHIDKeyboard.h"

#ifndef LED_PINS
#define LED_PINS {48, 38}
#endif

const int LEDS[] = LED_PINS;
const int BOOT_BTN = 0;    // on-board BOOT button, pressed = LOW
const int EXT_PIN = 4;     // optional external button to GND, pressed = LOW
const uint32_t DEBOUNCE_MS = 40;
const uint32_t REPEAT_GUARD_MS = 800;  // holding the button does not send F23 again

USBHIDKeyboard Keyboard;

bool pressed = false;
uint32_t changed_at = 0;
uint32_t last_sent = 0;

void setColor(uint8_t r, uint8_t g, uint8_t b) {
  for (int pin : LEDS) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
    rgbLedWrite(pin, r, g, b);
#else
    neopixelWrite(pin, r, g, b);
#endif
  }
}

void setup() {
  pinMode(BOOT_BTN, INPUT_PULLUP);
  pinMode(EXT_PIN, INPUT_PULLUP);
  setColor(0, 18, 4);  // dim green: console is on
  Keyboard.begin();
  USB.productName("PlayStation D RESET");
  USB.begin();
}

void loop() {
  bool now = digitalRead(BOOT_BTN) == LOW || digitalRead(EXT_PIN) == LOW;
  uint32_t t = millis();
  if (now != pressed && t - changed_at > DEBOUNCE_MS) {
    pressed = now;
    changed_at = t;
    if (pressed && t - last_sent > REPEAT_GUARD_MS) {
      last_sent = t;
      setColor(60, 60, 60);  // white flash on press
      Keyboard.press(KEY_F23);
      delay(30);
      Keyboard.release(KEY_F23);
    } else if (!pressed) {
      setColor(0, 18, 4);
    }
  }
  delay(5);
}
