// ============================================================================
//  早押しボタン 親機 (master)
//
//  - 子機からの押下を受け取り、最も早く押した 1 台に回答権を与える
//  - 正解 / 不正解ボタンで判定 → 効果音 + ランプで結果を表示し続ける (子機は押せない)
//  - 結果表示中に正解 / 不正解ボタンのどちらかを押すと、次のラウンドの受付を始める
//  - 受付中 (回答者がいない) に正解 / 不正解ボタンを押すと、その音とランプだけを出す (効果音)。
//    音が終わると受付中の表示に戻る。鳴っている間にもう一度押すと、最初から出し直す
//  - 起動時に「正解ボタン」を押したままにすると番号登録モード
// ============================================================================
#include <Arduino.h>
#include <esp_sleep.h>
#include <esp_timer.h>
#if __has_include(<esp_random.h>)
#include <esp_random.h>
#endif

#include "arbiter.h"
#include "audio.h"
#include "battery.h"
#include "battery_level.h"
#include "button.h"
#include "config.h"
#include "display.h"
#include "lamp.h"
#include "protocol.h"
#include "radio.h"
#include "registry.h"
#include "status_led.h"

namespace {

using proto::Result;
using proto::RoundState;

constexpr uint32_t kRed = 0xFF0000;
constexpr uint32_t kPurple = 0x7000FF;
constexpr uint32_t kCorrectColor = CORRECT_COLOR;      // 正解
constexpr uint32_t kIncorrectColor = INCORRECT_COLOR;  // 不正解
constexpr uint32_t kBaseColor = BASE_COLOR;            // 受付中 (白)
constexpr uint32_t kAnsweringColor = WINNER_COLOR;     // 回答中 (回答権を取った子機と同じ色)

Lamp g_lamp(PIN_LAMP, MASTER_LAMP_LEDS, LAMP_BRIGHTNESS);  // 中央のランプ 1 個
Registry g_registry;
buzzer::Arbiter g_arbiter(static_cast<int64_t>(ARBITRATION_WINDOW_MS) * 1000,
                          static_cast<int64_t>(EARLY_TOLERANCE_MS) * 1000);
Button g_btnCorrect(PIN_BTN_CORRECT);
Button g_btnIncorrect(PIN_BTN_INCORRECT);

// ---- ゲームの状態 ----
bool g_registerMode = false;
uint32_t g_bootId = 0;
uint32_t g_seq = 0;
uint16_t g_round = 1;
RoundState g_state = RoundState::Open;
uint8_t g_winnerMac[6] = {};
uint8_t g_winnerId = 0;
uint16_t g_judgeSeq = 0;
Result g_lastResult = Result::None;
uint8_t g_lastWinnerMac[6] = {};

// ---- 送信スケジュール ----
uint32_t g_lastBeaconMs = 0;
uint8_t g_burstLeft = 0;
uint32_t g_nextBurstMs = 0;

// ---- 回答中・結果表示・判定ボタン ----
uint32_t g_lockedSinceMs = 0;     // 回答者が決まった時刻
uint32_t g_resultSinceMs = 0;     // 結果表示を始めた時刻
uint32_t g_lastJudgeBtnMs = 0;    // 判定ボタンで最後に状態を変えた時刻
bool g_judgeBtnUsed = false;      // 起動してから判定ボタンで状態を変えたことがあるか

// ---- 受付中の効果音 (回答者がいないときに判定ボタン) ----
bool g_fxActive = false;          // 音とランプを出している
uint32_t g_fxSinceMs = 0;         // 出し始めた時刻

// ---- 子機の電池 (番号 - 1 で引く) ----
bool g_childLow[MAX_CHILDREN] = {};

// ---- PC 連携 (受信機) 向けの追加情報 ----
uint32_t g_lastInfoMs = 0;
bool g_infoNow = false;  // 次の loop() ですぐ送る
uint16_t g_buzzRound = 0;
uint8_t g_buzzId = 0;
uint8_t g_buzzCandidates = 0;
uint32_t g_buzzElapsedMs = 0;

void sendState() {
  proto::StatePacket p = {};
  proto::fillHeader(p.h, proto::MsgType::State, GROUP_ID);
  p.bootId = g_bootId;
  p.seq = ++g_seq;
  p.round = g_round;
  p.state = static_cast<uint8_t>(g_state);
  p.winnerId = g_winnerId;
  memcpy(p.winnerMac, g_winnerMac, 6);
  p.judgeSeq = g_judgeSeq;
  p.lastResult = static_cast<uint8_t>(g_lastResult);
  memcpy(p.lastWinnerMac, g_lastWinnerMac, 6);
  p.flags = g_registerMode ? proto::kFlagRegisterMode : 0;
  p.masterTimeUs = esp_timer_get_time();  // 送信直前に時刻を入れる
  radio::sendBroadcast(&p, sizeof(p));
}

// PC 連携の受信機に向けて、子機の接続・電池と、直近の回答者の情報を送る (docs/pc-link.md)
void sendInfo(uint32_t nowMs) {
  proto::InfoPacket p = {};
  proto::fillHeader(p.h, proto::MsgType::Info, GROUP_ID);
  p.bootId = g_bootId;
  p.registered = g_registry.count();
  uint8_t connected = 0;
  uint64_t connectedMask = 0;
  uint64_t lowMask = 0;
  for (uint8_t id = 1; id <= g_registry.count() && id <= 64; ++id) {
    if (!g_registry.isConnected(id, nowMs, CHILD_TIMEOUT_MS)) continue;
    const uint64_t bit = 1ULL << (id - 1);
    connectedMask |= bit;
    ++connected;
    if (g_childLow[id - 1]) lowMask |= bit;
  }
  p.connected = connected;
  p.connectedMask = connectedMask;
  p.lowBatteryMask = lowMask;
  p.masterBattery20mV = battery::encoded();
  p.flags = battery::low() ? proto::kInfoMasterBatteryLow : 0;
  p.buzzRound = g_buzzRound;
  p.buzzId = g_buzzId;
  p.buzzCandidates = g_buzzCandidates;
  p.buzzElapsedMs = g_buzzElapsedMs;
  radio::sendBroadcast(&p, sizeof(p));
}

// 状態が変わったら、取りこぼし対策で数回続けて送る
void requestBurst() {
  g_burstLeft = STATE_BURST_COUNT;
  g_nextBurstMs = millis();
}

void sendAssign(const uint8_t mac[6], uint8_t id, bool flash) {
  proto::AssignPacket p = {};
  proto::fillHeader(p.h, proto::MsgType::Assign, GROUP_ID);
  memcpy(p.targetMac, mac, 6);
  p.id = id;
  p.flags = flash ? proto::kAssignFlash : 0;
  // 子機は最大 64 台で ESP-NOW の peer 上限 (20) を超えるので、宛先を中に書いて一斉送信する
  radio::sendBroadcast(&p, sizeof(p));
}

void openRound() {
  ++g_round;
  if (g_round == 0) g_round = 1;
  g_state = RoundState::Open;
  memset(g_winnerMac, 0, 6);
  g_winnerId = 0;
  g_arbiter.reset(esp_timer_get_time());
  requestBurst();
}

// 判定して結果表示に入る。次の受付は、司会者がもう一度判定ボタンを押すまで始めない
void judge(Result result) {
  g_state = RoundState::Result;
  g_lastResult = result;
  memcpy(g_lastWinnerMac, g_winnerMac, 6);
  ++g_judgeSeq;
  g_resultSinceMs = millis();
  requestBurst();
  audio::play(result == Result::Correct ? audio::Sound::Correct : audio::Sound::Incorrect);
  Serial.printf("[judge] %s  (回答者 #%u)\n", result == Result::Correct ? "正解" : "不正解",
                g_winnerId);
}

// 受付中 (回答者がいない) の判定ボタン: 受付は続けたまま、その音とランプだけを出す。
// 音が終わると受付中の表示に戻る。鳴っている間に押し直すと、最初から出し直す。
// PC 連携には「回答者なしの判定」として知らせる (判定の通し番号を進める)
void playResultEffect(Result result) {
  g_lastResult = result;
  memset(g_lastWinnerMac, 0, 6);
  ++g_judgeSeq;
  requestBurst();
  g_fxActive = true;
  g_fxSinceMs = millis();
  audio::play(result == Result::Correct ? audio::Sound::Correct : audio::Sound::Incorrect);
  Serial.printf("[effect] %s の音 (受付中のまま)\n", result == Result::Correct ? "正解" : "不正解");
}

void exitRegisterMode() {
  g_registerMode = false;
  Serial.printf("[register] 終了: %u 台登録済み\n", g_registry.count());
  audio::play(audio::Sound::Startup);
  openRound();
}

void handlePress(const RxPacket& rx) {
  proto::PressPacket p;
  if (!proto::parse(rx.data, rx.len, &p)) return;
  const uint32_t nowMs = millis();
  g_registry.touch(rx.mac, nowMs);

  if (g_registerMode) {
    const bool isNew = g_registry.idOf(rx.mac) == 0;
    const uint8_t id = g_registry.assign(rx.mac, nowMs);
    if (id == 0) {
      Serial.println(F("[register] 登録数が上限に達しています"));
      return;
    }
    if (isNew) {
      Serial.printf("[register] #%u = %s\n", id, radio::macToString(rx.mac).c_str());
      audio::play(audio::Sound::BuzzIn);
    }
    sendAssign(rx.mac, id, /*flash=*/true);
    return;
  }

  if (g_state != RoundState::Open || p.round != g_round) return;

  uint8_t id = g_registry.idOf(rx.mac);
  if (id == 0) {
    id = g_registry.assign(rx.mac, nowMs);
    if (id != 0) sendAssign(rx.mac, id, false);
  }
  if (g_arbiter.offer(rx.mac, p.pressMasterUs, rx.rxUs) == buzzer::Arbiter::Offer::Accepted) {
    Serial.printf("[press] #%u  +%.1f ms\n", id,
                  static_cast<double>(p.pressMasterUs - g_arbiter.openUs()) / 1000.0);
  }
}

void handleHello(const RxPacket& rx) {
  proto::HelloPacket p;
  if (!proto::parse(rx.data, rx.len, &p)) return;
  const uint32_t nowMs = millis();
  g_registry.touch(rx.mac, nowMs);

  uint8_t id = g_registry.idOf(rx.mac);
  if (id == 0 && !g_registerMode) {
    // 未登録の子機には次の番号 (登録済みの台数 + 1) を自動で割り当てる
    id = g_registry.assign(rx.mac, nowMs);
    if (id != 0) {
      Serial.printf("[join] #%u = %s\n", id, radio::macToString(rx.mac).c_str());
    }
  }
  if (id != 0 && p.knownId != id) sendAssign(rx.mac, id, false);

  // 子機の電池残量 (0 = 電池なし)
  if (id != 0) {
    const int mv = buzzer::decodeBattery20mV(p.battery20mV);
    const bool wasLow = g_childLow[id - 1];
    const bool low = mv > 0 && buzzer::batteryLow(wasLow, mv, BATTERY_LOW_MV, 100);
    if (low != wasLow) {
      Serial.printf("[battery] #%u %.2f V %s\n", id, mv / 1000.0,
                    low ? "残量わずか" : "回復");
    }
    g_childLow[id - 1] = low;
  }
}

void processRadio() {
  RxPacket rx;
  while (radio::receive(&rx)) {
    proto::MsgType type;
    if (!proto::peekType(rx.data, rx.len, GROUP_ID, &type)) continue;
    switch (type) {
      case proto::MsgType::Press:
        handlePress(rx);
        break;
      case proto::MsgType::Hello:
        handleHello(rx);
        break;
      default:
        break;
    }
  }
}

void processArbiter() {
  if (g_registerMode || g_state != RoundState::Open) return;
  buzzer::Candidate winner;
  if (!g_arbiter.poll(esp_timer_get_time(), &winner)) return;

  g_state = RoundState::Locked;
  memcpy(g_winnerMac, winner.mac, 6);
  g_winnerId = g_registry.idOf(winner.mac);
  g_lockedSinceMs = millis();
  requestBurst();
  audio::play(audio::Sound::BuzzIn);

  // PC 連携用: 受付開始から押すまでの時間などを覚えて、すぐ送る
  const int64_t elapsedUs = winner.pressUs - g_arbiter.openUs();
  g_buzzRound = g_round;
  g_buzzId = g_winnerId;
  g_buzzCandidates = static_cast<uint8_t>(g_arbiter.candidateCount());
  g_buzzElapsedMs = elapsedUs > 0 ? static_cast<uint32_t>((elapsedUs + 500) / 1000) : 0;
  g_infoNow = true;
  Serial.printf("[buzz] 回答権: #%u  (+%.1f ms, 候補 %u 台)\n", g_winnerId,
                static_cast<double>(winner.pressUs - g_arbiter.openUs()) / 1000.0,
                static_cast<unsigned>(g_arbiter.candidateCount()));
}

// 正解・不正解ボタン
//   番号登録モード: どちらでも通常モードへ / 結果表示中: どちらでも次の受付へ
//   回答中: 判定 / 受付中: その音とランプだけ (効果音)
void processButtons(uint32_t nowMs) {
  // 2 つとも毎回読む (片方だけ読むと、読まなかった方の押下が次の loop() に持ち越される)
  const bool correct = g_btnCorrect.update(nowMs);
  const bool incorrect = g_btnIncorrect.update(nowMs);
  if (!correct && !incorrect) return;
  // 二度押しや、2 つをほぼ同時に押したときに、続けて状態が変わらないようにする
  if (g_judgeBtnUsed && nowMs - g_lastJudgeBtnMs < static_cast<uint32_t>(JUDGE_BUTTON_GUARD_MS)) {
    return;
  }
  g_judgeBtnUsed = true;
  g_lastJudgeBtnMs = nowMs;

  if (g_registerMode) {
    exitRegisterMode();
  } else if (g_state == RoundState::Result) {
    Serial.printf("[open] 次の受付 (ラウンド %u)\n", static_cast<unsigned>(g_round + 1));
    openRound();
  } else if (g_state == RoundState::Open) {
    playResultEffect(correct ? Result::Correct : Result::Incorrect);
  } else {
    judge(correct ? Result::Correct : Result::Incorrect);
  }
}

// 効果音の音が終わった・回答者が決まった・番号登録モードになったら、効果音の表示をやめる
void updateEffect() {
  if (!g_fxActive) return;
  if (g_registerMode || g_state != RoundState::Open || !audio::playing()) g_fxActive = false;
}

void processBroadcast(uint32_t nowMs) {
  if (g_burstLeft > 0 && static_cast<int32_t>(nowMs - g_nextBurstMs) >= 0) {
    sendState();
    --g_burstLeft;
    g_nextBurstMs = nowMs + STATE_BURST_GAP_MS;
    g_lastBeaconMs = nowMs;
  } else if (nowMs - g_lastBeaconMs >= BEACON_INTERVAL_MS) {
    sendState();
    g_lastBeaconMs = nowMs;
  }
}

// PC 連携用の追加情報: 1 秒ごと + 回答者が決まったとき。
// 状態 (State) の送信のあとに呼ぶので、子機への知らせが遅れることはない
void processInfo(uint32_t nowMs) {
  if (!g_infoNow && nowMs - g_lastInfoMs < INFO_INTERVAL_MS) return;
  g_infoNow = false;
  g_lastInfoMs = nowMs;
  sendInfo(nowMs);
}

// 中央のランプ
//   受付中 = 白
//   回答中 = 回答権の色 (子機と同じ)。最初に点滅
//   結果表示中 = 正解は赤・不正解は青。最初に点滅
//   受付中の効果音 = 結果表示中と同じ光り方で、音が終わるまで
//   (点滅の速さと長さは、子機と同じ BUZZ_BLINK_* / JUDGE_BLINK_*)
//   番号登録モード = 紫でゆっくり明滅
void renderLamps(uint32_t nowMs) {
  uint32_t color = 0;

  if (g_registerMode) {
    color = Lamp::scale(kPurple, Lamp::breathe(nowMs, 2000, 10, 140));
  } else if (g_state == RoundState::Locked) {
    const uint32_t e = nowMs - g_lockedSinceMs;
    color = e < BUZZ_BLINK_MS ? Lamp::blink(e, kAnsweringColor, BUZZ_BLINK_HALF_MS) : kAnsweringColor;
  } else if (g_state == RoundState::Result || g_fxActive) {
    const uint32_t e = nowMs - (g_fxActive ? g_fxSinceMs : g_resultSinceMs);
    const uint32_t result = g_lastResult == Result::Correct ? kCorrectColor : kIncorrectColor;
    color = e < JUDGE_BLINK_MS ? Lamp::blink(e, result, JUDGE_BLINK_HALF_MS) : result;
  } else {
    color = kBaseColor;
    // 親機の電池残量わずか: 受付中に 4 秒ごとに暗い赤で短く光る
    if (battery::low() && (nowMs % 4000) < 150) color = Lamp::scale(kRed, 80);
  }

  g_lamp.fill(color);
  g_lamp.show();
}

// 正解・不正解ボタンの内蔵 LED
//   点灯: 判定待ち (回答者が決まった) / 点滅: 結果表示中・番号登録モード (押すと次へ進む) / 消灯: 受付中
void renderJudgeButtonLeds(uint32_t nowMs) {
  if (PIN_JUDGE_LED < 0) return;
  static int shownLevel = -1;
  int level = 0;
  if (g_registerMode) {
    level = (nowMs / 500) % 2 == 0 ? BUTTON_LED_LEVEL : 0;
  } else if (g_state == RoundState::Result) {
    level = ((nowMs - g_resultSinceMs) / 500) % 2 == 0 ? BUTTON_LED_LEVEL : 0;
  } else if (g_state == RoundState::Locked) {
    level = BUTTON_LED_LEVEL;
  }
  if (level != shownLevel) {
    analogWrite(PIN_JUDGE_LED, level);
    shownLevel = level;
  }
}

// 待機中の表示: 接続台数 → (親機の電池残量) → (電池が少ない子機の番号) を 2 秒ごとに切り替える
void renderIdleDisplay(uint32_t nowMs) {
  constexpr int kMaxLowShown = 8;
  uint8_t lowIds[kMaxLowShown];
  int lowCount = 0;
  for (uint8_t id = 1; id <= g_registry.count() && lowCount < kMaxLowShown; ++id) {
    if (g_childLow[id - 1] && g_registry.isConnected(id, nowMs, CHILD_TIMEOUT_MS)) {
      lowIds[lowCount++] = id;
    }
  }
  const int selfPages = battery::low() ? 1 : 0;
  const int pages = 1 + selfPages + lowCount;
  const int page = static_cast<int>((nowMs / 2000) % pages);
  if (page == 0) {
    display::showConnected(g_registry.connected(nowMs, CHILD_TIMEOUT_MS));
  } else if (page <= selfPages) {
    display::showBattery(battery::percent());
  } else {
    display::showLowChild(lowIds[page - 1 - selfPages]);
  }
}

void renderDisplay(uint32_t nowMs) {
  if (g_registerMode) {
    display::showRegister(g_registry.count() + 1);
  } else if (g_state == RoundState::Locked ||
             (g_state == RoundState::Result && g_winnerId != 0)) {
    display::showWinner(g_winnerId);  // 結果表示中も、判定された子機の番号を出したままにする
  } else {
    renderIdleDisplay(nowMs);
  }
  status_led::set(g_registerMode ? (nowMs / 250) % 2 == 0 : true);
}

// 起動時に正解ボタンが押されていたら番号登録モードに入る
bool checkRegisterModeAtBoot() {
  if (!g_btnCorrect.raw()) return false;
  const uint32_t start = millis();
  while (millis() - start < REGISTER_HOLD_MS) {
    if (!g_btnCorrect.raw()) return false;
    delay(10);
  }
  return true;
}

// 起動時のランプ確認: 正解の色 → 不正解の色
void lampTest() {
  g_lamp.fill(kCorrectColor);
  g_lamp.show();
  delay(300);
  g_lamp.fill(kIncorrectColor);
  g_lamp.show();
  delay(300);
  g_lamp.clear();
  g_lamp.show();
}

// 電池切れ寸前: 電池を守るため、ランプ・表示・無線を止めて休止する (電源ボタンの入れ直しで復帰)
void shutdownForLowBattery() {
  Serial.println(F("[battery] 電池切れ寸前のため停止します。充電してから電源を入れ直してください"));
  if (PIN_JUDGE_LED >= 0) analogWrite(PIN_JUDGE_LED, 0);
  for (int i = 0; i < 3; ++i) {
    g_lamp.fill(Lamp::scale(kRed, 120));
    g_lamp.show();
    delay(150);
    g_lamp.clear();
    g_lamp.show();
    delay(150);
  }
  display::blank();
  status_led::set(false);
  Serial.flush();
  esp_deep_sleep_start();
}

}  // namespace

void setup() {
  Serial.begin(115200);
  delay(50);
  status_led::begin();
  if (PIN_JUDGE_LED >= 0) {
    pinMode(PIN_JUDGE_LED, OUTPUT);
    digitalWrite(PIN_JUDGE_LED, LOW);
  }
  g_btnCorrect.begin();
  g_btnIncorrect.begin();
  g_lamp.begin();
  display::begin();
  display::showBoot();
  g_registry.begin();
  g_bootId = esp_random();

  if (checkRegisterModeAtBoot()) {
    g_registerMode = true;
    g_registry.clear();
    memset(g_childLow, 0, sizeof(g_childLow));
    Serial.println(F("[register] 番号登録モード: 子機のボタンを番号順に押してください"));
    Serial.println(F("[register] 終わったら正解/不正解ボタンのどちらかを押すと通常モードに戻ります"));
  }

  if (!radio::begin(WIFI_CHANNEL, 64)) {
    Serial.println(F("[radio] ESP-NOW の初期化に失敗しました"));
    while (true) {
      g_lamp.fill((millis() / 300) % 2 ? kRed : 0);
      g_lamp.show();
      delay(10);
    }
  }

  uint8_t mac[6];
  radio::ownMac(mac);
  Serial.println();
  Serial.println(F("=== 早押しボタン 親機 ==="));
  Serial.printf("FW %d.%d  MAC %s  CH %d  GROUP %d  登録済み子機 %u 台\n", FW_VERSION_MAJOR,
                FW_VERSION_MINOR, radio::macToString(mac).c_str(), WIFI_CHANNEL, GROUP_ID,
                g_registry.count());

  // 起動時に電池残量を表示 ("b 87")
  battery::begin();
  if (battery::present()) {
    display::showBattery(battery::percent());
    Serial.printf("[battery] %d mV (%d%%)\n", battery::millivolts(), battery::percent());
  }

  audio::begin();
  lampTest();
  delay(battery::present() ? 600 : 0);
  audio::play(audio::Sound::Startup);

  g_arbiter.reset(esp_timer_get_time());
  requestBurst();
}

void loop() {
  processRadio();
  processArbiter();
  processButtons(millis());
  // 上の処理の中で millis() を記録することがあるので、時刻はここで取り直す
  // (古い時刻との差を取ると負になり、uint32_t で巨大な値になってしまう)
  const uint32_t nowMs = millis();
  processBroadcast(nowMs);
  processInfo(nowMs);
  battery::update(nowMs);
  if (battery::critical()) shutdownForLowBattery();
  audio::update();
  updateEffect();
  renderLamps(nowMs);
  renderJudgeButtonLeds(nowMs);
  renderDisplay(nowMs);
  delay(1);
}
