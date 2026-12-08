/*
  SUPER TOILET - NHOM 13 (ESP32, mo phong tren Wokwi)

  ESP32 -> MQTT -> backend/mqtt_worker.py -> Firestore/Local -> dashboard Streamlit

  Topic ESP32 PUBLISH:
    sensor/poop        ket luan "phat hien" (MQ-135 + TCS3200)            (ID 1)
    sensor/telemetry   so do dinh ky -> collection readings               (ID 4)
    sensor/occupancy   vao/ra ghe -> events seat_in/seat_out, "ngoi lau"  (ID 3,6)
    sensor/session     tung lan su dung -> collection sessions            (ID 4)
    event/flush        ack xa nuoc {state: flushing|ready, cmd_id}        (ID 2)
    status/heartbeat   nhip tim 30 giay -> dashboard hien Online          (ID 7)
    status/device      online/offline (retained, LWT)
  Topic ESP32 SUBSCRIBE:
    cmd/flush          {"cmd_id":"ab12cd34"} tu backend                   (ID 2)

  Thu vien: PubSubClient, ESP32Servo (libraries.txt)
*/

#include <WiFi.h>
#include <PubSubClient.h>
#include <ESP32Servo.h>
#include <time.h>

// CONFIG 
#define DEMO_MODE 1            // 1 = rut ngan thoi gian de demo; 0 = so lieu cua de an

const char*    WIFI_SSID = "Wokwi-GUEST";
const char*    WIFI_PASS = "";
const int      WIFI_CH   = 6;

const char*    MQTT_HOST = "broker.hivemq.com";
const uint16_t MQTT_PORT = 1883;

// PHAI TRUNG voi MQTT_BASE trong .env cua backend. Broker cong cong dung chung -> dat ten rieng.
#define TOPIC_BASE   "nhom13_toilet"
#define T_POOP        TOPIC_BASE "/sensor/poop"
#define T_TELEMETRY   TOPIC_BASE "/sensor/telemetry"
#define T_OCCUPANCY   TOPIC_BASE "/sensor/occupancy"
#define T_SESSION     TOPIC_BASE "/sensor/session"
#define T_FLUSH_EVT   TOPIC_BASE "/event/flush"
#define T_HEARTBEAT   TOPIC_BASE "/status/heartbeat"
#define T_STATUS      TOPIC_BASE "/status/device"
#define T_CMD_FLUSH   TOPIC_BASE "/cmd/flush"

// DAY NOI
// Cam bien analog chi dung ADC1 (GPIO32-39) vi ADC2 khong chay khi bat WiFi
#define PIN_MQ_AO    34
#define PIN_FSR      35
#define PIN_S0       25
#define PIN_S1       26
#define PIN_S2       27
#define PIN_S3       14
#define PIN_TCS_OUT  33
#define PIN_SERVO    18
#define PIN_LED_R    19
#define PIN_LED_G    21
#define PIN_LED_B    22
#define LED_COMMON_ANODE false

// THAM SO 
#define SEC(x) ((x) * 1000UL)

#define MQ_BASELINE_SAMPLES 30
#define MQ_DELTA            400          // nguong mui = muc nen + 400 (gui len backend la gas_thr)
#define GAS_HOLD_MS         SEC(10)

#define TCS_HZ_PER_STEP 7.8125f          // = FULL_SCALE_HZ(10000) * 20% / 256 (khop chip)
#define COLOR_CONSEC    5
#define COL_R_MIN 90
#define COL_R_MAX 220
#define COL_G_MIN 40
#define COL_G_MAX 160
#define COL_B_MIN 0
#define COL_B_MAX 100

#define FUSION_WINDOW_MS  SEC(30)

#define FSR_ON            400
#define FSR_OFF           300
#define LEAVE_DEBOUNCE_MS SEC(5)

#define SERVO_REST    0
#define SERVO_PUSH    90
#define FLUSH_HOLD_MS 1500

#define SENSE_INTERVAL_MS SEC(1)
#define HEARTBEAT_MS      SEC(15)        // Wokwi chay cham nen gui day hon; phai < OFFLINE_AFTER_S
#if DEMO_MODE
  #define TELEMETRY_MS       SEC(15)
  #define NOTIFY_COOLDOWN_MS SEC(30)
#else
  #define TELEMETRY_MS       SEC(120)
  #define NOTIFY_COOLDOWN_MS SEC(300)
#endif

// BIEN TOAN CUC 
WiFiClient   wifiClient;
PubSubClient mqtt(wifiClient);
Servo        flushServo;

int gasRaw = 0, gasBaseline = 0;
int colR = 0, colG = 0, colB = 0;
int forceRaw = 0;

bool     gasOverActive = false;
uint32_t gasOverSince  = 0;
int      colorStreak   = 0;
bool     haveSmell = false, haveColor = false;
uint32_t smellStamp = 0, colorStamp = 0;
bool     everNotified = false;
uint32_t lastNotifyMs = 0;

bool     occupied = false;
bool     lowActive = false;
uint32_t lowSinceMs = 0;
uint32_t sitStartMs = 0;
uint32_t sitStartEpoch = 0;
bool     sessionDetected = false;

bool     flushing = false;
uint32_t flushStartMs = 0;
char     pendingCmdId[24] = "";

// TIEN ICH 
uint32_t nowEpoch() {
  time_t t = time(nullptr);
  return (t > 1700000000) ? (uint32_t)t : 0;   // 0 neu chua dong bo NTP (backend se dung gio may chu)
}

bool pub(const char* topic, const char* payload, bool retain = false) {
  if (!mqtt.connected()) return false;
  return mqtt.publish(topic, payload, retain);
}

int readAvg(int pin, int n) {
  long s = 0;
  for (int i = 0; i < n; i++) s += analogRead(pin);
  return (int)(s / n);
}

void ledWrite(uint8_t pin, bool on) { digitalWrite(pin, LED_COMMON_ANODE ? !on : on); }

void setLed(bool isOccupied) {          // co nguoi -> do, trong -> xanh la
  ledWrite(PIN_LED_R, isOccupied);
  ledWrite(PIN_LED_G, !isOccupied);
  ledWrite(PIN_LED_B, false);
}

// Lay chuoi gia tri cua "key" trong JSON phang, vd {"cmd_id":"ab12"} -> ab12
bool jsonString(const char* json, const char* key, char* out, size_t outLen) {
  char pat[32];
  snprintf(pat, sizeof(pat), "\"%s\"", key);
  const char* p = strstr(json, pat);
  if (!p) return false;
  p = strchr(p + strlen(pat), ':');
  if (!p) return false;
  p = strchr(p, '"');
  if (!p) return false;
  p++;
  const char* e = strchr(p, '"');
  if (!e) return false;
  size_t n = e - p;
  if (n >= outLen) n = outLen - 1;
  memcpy(out, p, n);
  out[n] = 0;
  return true;
}

// TCS3200 
float readFreq(bool s2, bool s3) {
  digitalWrite(PIN_S2, s2);
  digitalWrite(PIN_S3, s3);
  delay(20);
  unsigned long low = pulseIn(PIN_TCS_OUT, LOW, 250000UL);   // do rong xung LOW = nua chu ky
  if (low == 0) return 0;
  return 1000000.0f / (2.0f * low);
}

int freqToRGB(float f) {
  if (f <= 0) return 0;
  int v = (int)(f / TCS_HZ_PER_STEP + 0.5f) - 1;
  return constrain(v, 0, 255);
}

bool colorMatches(int r, int g, int b) {
  return r >= COL_R_MIN && r <= COL_R_MAX &&
         g >= COL_G_MIN && g <= COL_G_MAX &&
         b >= COL_B_MIN && b <= COL_B_MAX &&
         r >= g && g >= b;
}

// MQTT: GUI DU LIEU
void publishDetect() {
  char buf[256];
  snprintf(buf, sizeof(buf),
    "{\"ts\":%lu,\"gas\":%d,\"gas_base\":%d,\"r\":%d,\"g\":%d,\"b\":%d,\"detected\":true}",
    (unsigned long)nowEpoch(), gasRaw, gasBaseline, colR, colG, colB);
  pub(T_POOP, buf);
  Serial.printf("[PHAT HIEN] %s\n", buf);
}

void publishOccupancy(bool isOccupied) {
  char buf[96];
  snprintf(buf, sizeof(buf), "{\"ts\":%lu,\"occupied\":%s}",
    (unsigned long)nowEpoch(), isOccupied ? "true" : "false");
  pub(T_OCCUPANCY, buf);
}

void publishTelemetry() {
  char buf[256];
  snprintf(buf, sizeof(buf),
    "{\"ts\":%lu,\"gas\":%d,\"gas_thr\":%d,\"r\":%d,\"g\":%d,\"b\":%d,\"force\":%d,\"led\":\"%s\"}",
    (unsigned long)nowEpoch(), gasRaw, gasBaseline + MQ_DELTA, colR, colG, colB,
    forceRaw, occupied ? "red" : "green");
  pub(T_TELEMETRY, buf);
}

void publishHeartbeat() {
  char buf[256];
  uint32_t sitS = occupied ? (millis() - sitStartMs) / 1000 : 0;
  snprintf(buf, sizeof(buf),
    "{\"ts\":%lu,\"occupied\":%s,\"sit_s\":%lu,\"gas\":%d,\"r\":%d,\"g\":%d,\"b\":%d,"
    "\"force\":%d,\"led\":\"%s\"}",
    (unsigned long)nowEpoch(), occupied ? "true" : "false", (unsigned long)sitS,
    gasRaw, colR, colG, colB, forceRaw, occupied ? "red" : "green");
  pub(T_HEARTBEAT, buf);
}

void publishFlushEvent(const char* state) {
  char buf[128];
  snprintf(buf, sizeof(buf), "{\"ts\":%lu,\"state\":\"%s\",\"cmd_id\":\"%s\"}",
    (unsigned long)nowEpoch(), state, pendingCmdId);
  pub(T_FLUSH_EVT, buf);
}

// SERVO XA NUOC (ID 2) 
void startFlush(const char* cmdId) {
  if (flushing) return;                         // dang xa: bo qua (backend se bao that bai neu khong co ack)
  strncpy(pendingCmdId, cmdId, sizeof(pendingCmdId) - 1);
  pendingCmdId[sizeof(pendingCmdId) - 1] = 0;
  flushing = true;
  flushStartMs = millis();
  flushServo.write(SERVO_PUSH);
  publishFlushEvent("flushing");                // ack: backend ghi event "flush"
  Serial.printf("[XA NUOC] cmd=%s, servo keo can gat\n", pendingCmdId);
}

void servoTask(uint32_t now) {
  if (flushing && now - flushStartMs >= FLUSH_HOLD_MS) {
    flushServo.write(SERVO_REST);
    flushing = false;
    publishFlushEvent("ready");
    Serial.println("[XA NUOC] xong");
  }
}

void onMessage(char* topic, byte* payload, unsigned int len) {
  if (strcmp(topic, T_CMD_FLUSH) != 0) return;
  char msg[160];
  unsigned int n = len < sizeof(msg) - 1 ? len : sizeof(msg) - 1;
  memcpy(msg, payload, n);
  msg[n] = 0;
  char id[24] = "";
  jsonString(msg, "cmd_id", id, sizeof(id));
  startFlush(id);
}

// FSR + LED (ID 3)
void finishSession() {
  uint32_t sitS = (lowSinceMs - sitStartMs) / 1000;     // dung luc luc bat dau giam, khong cong 5s cho
  uint32_t tsOut = sitStartEpoch ? sitStartEpoch + sitS : 0;

  char buf[200];
  snprintf(buf, sizeof(buf),
    "{\"ts_in\":%lu,\"ts_out\":%lu,\"sit_s\":%lu,\"detected\":%s}",
    (unsigned long)sitStartEpoch, (unsigned long)tsOut, (unsigned long)sitS,
    sessionDetected ? "true" : "false");
  pub(T_SESSION, buf);          // backend tu dem so lan xa va tinh luong nuoc
  Serial.printf("[PHIEN] %s\n", buf);

  occupied = false;
  lowActive = false;
  setLed(false);
  publishOccupancy(false);
}

void fsrTask(uint32_t now) {
  static uint32_t last = 0;
  if (now - last < 100) return;
  last = now;

  forceRaw = readAvg(PIN_FSR, 8);

  if (!occupied) {
    if (forceRaw >= FSR_ON) {
      occupied = true;
      sitStartMs = now;
      sitStartEpoch = nowEpoch();
      sessionDetected = false;
      lowActive = false;
      setLed(true);
      publishOccupancy(true);
      Serial.println("[FSR] co nguoi -> LED do");
    }
  } else {
    if (forceRaw < FSR_OFF) {
      if (!lowActive) { lowActive = true; lowSinceMs = now; }
      else if (now - lowSinceMs >= LEAVE_DEBOUNCE_MS) finishSession();
    } else {
      lowActive = false;
    }
  }
}

// MQ-135 + TCS3200 (ID 1) 
void calibrateBaseline() {
  long sum = 0;
  for (int i = 0; i < MQ_BASELINE_SAMPLES; i++) {
    sum += readAvg(PIN_MQ_AO, 8);
    delay(100);
  }
  gasBaseline = (int)(sum / MQ_BASELINE_SAMPLES);
  Serial.printf("[MQ-135] muc nen = %d, nguong mui = %d\n", gasBaseline, gasBaseline + MQ_DELTA);
}

void sensorTask(uint32_t now) {
  static uint32_t last = 0;
  if (now - last < SENSE_INTERVAL_MS) return;
  last = now;

  gasRaw = readAvg(PIN_MQ_AO, 16);
  colR = freqToRGB(readFreq(LOW,  LOW));
  colG = freqToRGB(readFreq(HIGH, HIGH));
  colB = freqToRGB(readFreq(HIGH, LOW));

  if ((gasRaw - gasBaseline) > MQ_DELTA) {
    if (!gasOverActive) { gasOverActive = true; gasOverSince = now; }
  } else {
    gasOverActive = false;
  }
  bool smellOk = gasOverActive && (now - gasOverSince >= GAS_HOLD_MS);

  colorStreak = colorMatches(colR, colG, colB) ? colorStreak + 1 : 0;
  bool colorOk = (colorStreak >= COLOR_CONSEC);

  if (smellOk) { haveSmell = true; smellStamp = now; }
  if (colorOk) { haveColor = true; colorStamp = now; }

  bool recentSmell = haveSmell && (now - smellStamp <= FUSION_WINDOW_MS);
  bool recentColor = haveColor && (now - colorStamp <= FUSION_WINDOW_MS);
  bool cooldownOk  = !everNotified || (now - lastNotifyMs >= NOTIFY_COOLDOWN_MS);

  if (recentSmell && recentColor && cooldownOk) {
    publishDetect();
    everNotified = true;
    lastNotifyMs = now;
    haveSmell = haveColor = false;
    if (occupied) sessionDetected = true;
  }

  Serial.printf("[SENSOR] gas=%d (nen %d) | RGB=%d,%d,%d | mui=%d mau=%d | FSR=%d %s\n",
    gasRaw, gasBaseline, colR, colG, colB, smellOk, colorOk, forceRaw,
    occupied ? "CO NGUOI" : "TRONG");
}

// WIFI + MQTT ket noi va dong bo thoi gian NTP
void netTask(uint32_t now) {
  static bool timeCfg = false;
  static bool tried = false;
  static uint32_t lastTry = 0;

  if (WiFi.status() != WL_CONNECTED) return;

  if (!timeCfg) {
    configTime(7 * 3600, 0, "pool.ntp.org", "time.google.com");
    timeCfg = true;
    Serial.print("[WIFI] IP = ");
    Serial.println(WiFi.localIP());
  }

  if (mqtt.connected()) return;
  if (tried && now - lastTry < SEC(5)) return;
  tried = true;
  lastTry = now;

  String cid = "toilet-esp32-" + String((uint32_t)esp_random(), HEX);
  Serial.println("[MQTT] dang ket noi...");
  if (mqtt.connect(cid.c_str(), nullptr, nullptr, T_STATUS, 1, true, "{\"online\":false}")) {
    mqtt.subscribe(T_CMD_FLUSH, 1);
    mqtt.publish(T_STATUS, "{\"online\":true}", true);
    Serial.println("[MQTT] OK, da subscribe " T_CMD_FLUSH);
  } else {
    Serial.printf("[MQTT] that bai, rc=%d\n", mqtt.state());
  }
}

void periodicTask(uint32_t now) {
  static uint32_t lastTele = 0, lastBeat = 0;
  static bool first = true;
  if (!mqtt.connected()) return;
  if (first || now - lastBeat >= HEARTBEAT_MS) { lastBeat = now; publishHeartbeat(); }
  if (first || now - lastTele >= TELEMETRY_MS) { lastTele = now; publishTelemetry(); }
  first = false;
}



void setup() {
  Serial.begin(115200);

  pinMode(PIN_S0, OUTPUT); pinMode(PIN_S1, OUTPUT);
  pinMode(PIN_S2, OUTPUT); pinMode(PIN_S3, OUTPUT);
  pinMode(PIN_TCS_OUT, INPUT);
  digitalWrite(PIN_S0, HIGH);     // S0=H, S1=L -> thang 20%
  digitalWrite(PIN_S1, LOW);

  pinMode(PIN_LED_R, OUTPUT); pinMode(PIN_LED_G, OUTPUT); pinMode(PIN_LED_B, OUTPUT);
  setLed(false);

  analogReadResolution(12);
  pinMode(PIN_MQ_AO, INPUT);
  pinMode(PIN_FSR, INPUT);

  ESP32PWM::allocateTimer(0);
  flushServo.setPeriodHertz(50);
  flushServo.attach(PIN_SERVO, 500, 2400);
  flushServo.write(SERVO_REST);

  Serial.println("Lay muc nen MQ-135 (giu ppm thap luc nay)...");
  calibrateBaseline();

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS, WIFI_CH);

  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setKeepAlive(120);         
  mqtt.setCallback(onMessage);
  mqtt.setBufferSize(512);
}

void loop() {
  uint32_t now = millis();

  netTask(now);
  if (mqtt.connected()) mqtt.loop();

  fsrTask(now);
  sensorTask(now);
  servoTask(now);
  periodicTask(now);
}
