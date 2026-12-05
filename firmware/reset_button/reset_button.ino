// Кнопка RESET консоли на плате Waveshare RP2040-Zero (без пайки).
//
// Пластиковая кнопка корпуса давит на кнопку BOOT платы. Плата подключена к компьютеру как
// USB-клавиатура и при нажатии «жмёт» клавишу F23 — её нет на обычных клавиатурах, а программа
// Shadow Moses слушает её и закрывает игру (как SELECT + START на геймпаде).
// Встроенный светодиод (WS2812 на GPIO16) горит, пока консоль включена, и мигает при нажатии.
//
// Сборка: arduino-cli compile --fqbn rp2040:rp2040:waveshare_rp2040_zero --output-dir build .
// Прошивка: зажать BOOT, подключить плату к ПК, отпустить — появится диск RPI-RP2,
// скопировать на него reset_button.ino.uf2.

#include <Adafruit_NeoPixel.h>
#include <Keyboard.h>

const int LED_PIN = 16;
const uint32_t DEBOUNCE_MS = 40;
const uint32_t REPEAT_GUARD_MS = 800;  // удержание кнопки не «жмёт» F23 повторно

Adafruit_NeoPixel led(1, LED_PIN, NEO_GRB + NEO_KHZ800);

const uint32_t COLOR_ON = Adafruit_NeoPixel::Color(0, 18, 4);       // тусклый зелёный: консоль работает
const uint32_t COLOR_PRESS = Adafruit_NeoPixel::Color(60, 60, 60);  // белая вспышка при нажатии

bool pressed = false;
uint32_t changed_at = 0;
uint32_t last_sent = 0;

void setColor(uint32_t c) {
  led.setPixelColor(0, c);
  led.show();
}

void setup() {
  led.begin();
  setColor(COLOR_ON);
  Keyboard.begin();
}

void loop() {
  bool now = BOOTSEL;  // кнопка BOOT платы (читается через макрос ядра arduino-pico)
  uint32_t t = millis();
  if (now != pressed && t - changed_at > DEBOUNCE_MS) {
    pressed = now;
    changed_at = t;
    if (pressed && t - last_sent > REPEAT_GUARD_MS) {
      last_sent = t;
      setColor(COLOR_PRESS);
      Keyboard.press(KEY_F23);
      delay(30);
      Keyboard.release(KEY_F23);
    } else if (!pressed) {
      setColor(COLOR_ON);
    }
  }
  delay(5);
}
