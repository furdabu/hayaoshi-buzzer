// 効果音 (DFPlayer Mini + スピーカー)
#pragma once

#include <stdint.h>

namespace audio {

// microSD の /mp3/0001.mp3 〜 0004.mp3 に対応
enum class Sound : uint8_t {
  Correct = 1,    // 正解   (ピンポーン)
  Incorrect = 2,  // 不正解 (ブッブー)
  BuzzIn = 3,     // 回答者が決まった (ピコーン)
  Startup = 4,    // 起動音
};

void begin();
void play(Sound sound);  // 鳴っている音は止めて、最初から鳴らす
void update();           // loop() から毎回呼ぶ
bool dfplayerReady();
// 最後に play() した音がまだ鳴っているか。
// DFPlayer の「再生が終わった」知らせで分かる。知らせが来ない (返事の線がない) DFPlayer では、
// 鳴らしてから AUDIO_NO_REPLY_PLAY_MS たったら終わったことにする
bool playing();

}  // namespace audio
