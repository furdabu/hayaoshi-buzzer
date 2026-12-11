#include "audio.h"

#include <Arduino.h>
#include <DFRobotDFPlayerMini.h>

#include "config.h"

// 1 にすると、起動時の応答確認を省略する (確認しても失敗するだけの互換品で、起動を少し速くしたいとき)
#ifndef DFPLAYER_SKIP_CHECK
#define DFPLAYER_SKIP_CHECK 0
#endif

// DFPlayer から返事が来ないとき (起動時の応答確認に失敗・省略したとき)、鳴らしてから何 ms で
// 再生が終わったことにするか。同梱でいちばん長い音 (正解, 約 1.9 秒) に合わせている
#ifndef AUDIO_NO_REPLY_PLAY_MS
#define AUDIO_NO_REPLY_PLAY_MS 2000
#endif
// 返事が来る DFPlayer でも、「再生が終わった」知らせを取りこぼしたときのための上限 (ms)
#ifndef AUDIO_MAX_PLAY_MS
#define AUDIO_MAX_PLAY_MS 10000
#endif

namespace audio {
namespace {

// DFPlayer から何バイト届いたかを数える (届かないのか、届いても読めないのかを見分けるため)
class CountingStream : public Stream {
 public:
  explicit CountingStream(Stream& s) : s_(s) {}
  int available() override { return s_.available(); }
  int read() override {
    const int c = s_.read();
    if (c >= 0) ++count_;
    return c;
  }
  int peek() override { return s_.peek(); }
  size_t write(uint8_t b) override { return s_.write(b); }
  void flush() override { s_.flush(); }
  uint32_t count() const { return count_; }

 private:
  Stream& s_;
  uint32_t count_ = 0;
};

CountingStream g_link(Serial2);
DFRobotDFPlayerMini g_df;
bool g_dfReady = false;
bool g_dfAnswers = false;   // 起動時の応答確認が通った (= 「再生が終わった」知らせも届く)
bool g_playing = false;
uint32_t g_playSinceMs = 0;

// 鳴らし直した直後に届く「終わった」知らせは、止めた前の音のものかもしれないので無視する
constexpr uint32_t kIgnoreFinishMs = 300;

// 応答確認に失敗したとき、理由をシリアルに出す
void printWhyNoAnswer() {
  const uint8_t type = g_df.readType();
  const uint16_t value = g_df.read();
  Serial.printf("[audio] DFPlayer の応答確認に失敗 (受信 %u バイト, 種類 %u, 値 %u)\n",
                static_cast<unsigned>(g_link.count()), type, value);
  // DFPlayer の返事は 1 回 10 バイト。それより少ないのは、線の雑音などで返事ではない
  if (g_link.count() < 10) {
    Serial.println(F("[audio]  → DFPlayer から返事が届いていません。"
                     "DFPlayer の電源 (VCC と GND)、送受信の線 (RX / TX の取り違え、1kΩ の向こう側) を確認してください"));
  } else if (type == DFPlayerError && value == Busy) {
    Serial.println(F("[audio]  → DFPlayer は動いていますが、microSD が見つかりません。"
                     "奥まで挿さっているか、FAT32 か確認してください"));
  } else if (type == DFPlayerCardRemoved) {
    Serial.println(F("[audio]  → microSD が抜けています"));
  } else if (type == TimeOut) {
    Serial.println(F("[audio]  → 返事は届いていますが、読めません。受信の線 (DFPlayer の TX 側) の接触、または互換品の可能性"));
  } else {
    Serial.println(F("[audio]  → 想定外の返事です (互換品の可能性)"));
  }
}

}  // namespace

void begin() {
  Serial2.begin(9600, SERIAL_8N1, PIN_DF_RX, PIN_DF_TX);
#if DFPLAYER_SKIP_CHECK
  g_df.begin(g_link, /*isACK=*/false, /*doReset=*/true);
  delay(1000);
  Serial.println(F("[audio] DFPlayer の応答確認は省略 (DFPLAYER_SKIP_CHECK=1)"));
#else
  if (g_df.begin(g_link, /*isACK=*/true, /*doReset=*/true)) {
    g_dfAnswers = true;
    Serial.printf("[audio] DFPlayer OK (受信 %u バイト)\n", static_cast<unsigned>(g_link.count()));
  } else {
    printWhyNoAnswer();
    // 応答確認だけが通らない互換品もあるので、確認なしで鳴らしてみる
    Serial.println(F("[audio] 応答確認なしで、音を鳴らす命令は送ります"));
  }
  // 以降は応答待ちでループが止まらないように ACK なしで再設定する (リセットはしない)
  g_df.begin(g_link, /*isACK=*/false, /*doReset=*/false);
#endif
  g_dfReady = true;
  g_df.volume(AUDIO_VOLUME);
}

void play(Sound sound) {
  if (!g_dfReady) return;
  g_df.playMp3Folder(static_cast<int>(sound));
  g_playing = true;
  g_playSinceMs = millis();
}

void update() {
  const uint32_t nowMs = millis();
  const uint32_t elapsed = nowMs - g_playSinceMs;
  // DFPlayer からの知らせを読む。使うのは「再生が終わった」だけ
  while (g_df.available()) {
    if (g_df.readType() == DFPlayerPlayFinished && elapsed >= kIgnoreFinishMs) g_playing = false;
  }
  const uint32_t limit = g_dfAnswers ? AUDIO_MAX_PLAY_MS : AUDIO_NO_REPLY_PLAY_MS;
  if (g_playing && elapsed >= limit) g_playing = false;
}

bool dfplayerReady() { return g_dfReady; }

bool playing() { return g_playing; }

}  // namespace audio
