import re
import threading
import time
import requests

from kivy.app import App
from kivy.clock import Clock
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.textinput import TextInput

from jnius import autoclass, PythonJavaClass, java_method

# ここに自分のYouTube Data API v3キーを入れる
API_KEY = "ここに自分のAPIキーを入れる"

PythonActivity = autoclass("org.kivy.android.PythonActivity")
TextToSpeech = autoclass("android.speech.tts.TextToSpeech")
Locale = autoclass("java.util.Locale")


class TtsInitListener(PythonJavaClass):
    __javainterfaces__ = ["android/speech/tts/TextToSpeech$OnInitListener"]

    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    @java_method("(I)V")
    def onInit(self, status):
        self.callback(status == TextToSpeech.SUCCESS)


def extract_video_id(url_or_id: str) -> str:
    text = url_or_id.strip()
    m = re.search(r"(?:v=|/live/|youtu\.be/|/shorts/)([A-Za-z0-9_-]{11})", text)
    return m.group(1) if m else text


class ChatReaderApp(App):
    def build(self):
        self.running = False
        self.tts_ready = False
        self.tts = None
        self._init_tts()

        root = BoxLayout(orientation="vertical", padding=24, spacing=16)

        root.add_widget(Label(
            text="YouTube チャット読み上げ",
            size_hint_y=None,
            height="48dp",
            font_size="22sp",
        ))

        self.url_input = TextInput(
            hint_text="YouTubeの配信URLまたは動画IDを入力",
            multiline=False,
            size_hint_y=None,
            height="56dp",
            font_size="16sp",
        )
        root.add_widget(self.url_input)

        btn_row = BoxLayout(size_hint_y=None, height="56dp", spacing=12)
        self.btn_start = Button(text="読み上げ開始", font_size="18sp")
        self.btn_start.bind(on_press=self.start_reading)
        self.btn_stop = Button(text="停止", font_size="18sp", disabled=True)
        self.btn_stop.bind(on_press=self.stop_reading)
        btn_row.add_widget(self.btn_start)
        btn_row.add_widget(self.btn_stop)
        root.add_widget(btn_row)

        self.status_label = Label(
            text="待機中",
            font_size="16sp",
        )
        root.add_widget(self.status_label)

        return root

    def _init_tts(self):
        def on_inited(ok):
            if ok and self.tts:
                self.tts.setLanguage(Locale.JAPAN)
                self.tts.setSpeechRate(1.1)
                self.tts_ready = True

        self._tts_listener = TtsInitListener(on_inited)
        self.tts = TextToSpeech(PythonActivity.mActivity, self._tts_listener)

    def _speak(self, text: str):
        if self.tts and self.tts_ready:
            self.tts.speak(text, TextToSpeech.QUEUE_ADD, None, None)

    def set_status(self, msg: str):
        Clock.schedule_once(lambda dt: setattr(self.status_label, "text", msg), 0)

    def start_reading(self, instance):
        if not API_KEY or API_KEY == "ここに自分のAPIキーを入れる":
            self.set_status("main.py に API_KEY を設定してください")
            return

        video_id = extract_video_id(self.url_input.text)
        if not video_id:
            self.set_status("URLまたは動画IDを入力してください")
            return

        self.running = True
        self.btn_start.disabled = True
        self.btn_stop.disabled = False
        self.set_status(f"チャットID取得中... ({video_id})")
        self._speak("チャット読み上げを開始します")

        threading.Thread(target=self._poll_loop, args=(video_id,), daemon=True).start()

    def stop_reading(self, instance):
        self.running = False
        self.btn_start.disabled = False
        self.btn_stop.disabled = True
        if self.tts:
            self.tts.stop()
        self.set_status("停止中")

    def _poll_loop(self, video_id: str):
        try:
            res = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "liveStreamingDetails", "id": video_id, "key": API_KEY},
                timeout=10,
            )
            res.raise_for_status()
            items = res.json().get("items", [])
            live_chat_id = (
                items[0].get("liveStreamingDetails", {}).get("activeLiveChatId")
                if items
                else None
            )
            if not live_chat_id:
                self.set_status("ライブチャットが見つかりません")
                Clock.schedule_once(lambda dt: self.stop_reading(None), 0)
                return

            self.set_status("読み上げ中...")
            next_page_token = None
            poll_interval = 5.0

            while self.running:
                params = {
                    "liveChatId": live_chat_id,
                    "part": "snippet,authorDetails",
                    "key": API_KEY,
                }
                if next_page_token:
                    params["pageToken"] = next_page_token

                chat_res = requests.get(
                    "https://www.googleapis.com/youtube/v3/liveChat/messages",
                    params=params,
                    timeout=10,
                )
                if chat_res.status_code == 200:
                    data = chat_res.json()
                    next_page_token = data.get("nextPageToken", next_page_token)
                    interval_ms = data.get("pollingIntervalMillis")
                    if isinstance(interval_ms, (int, float)) and interval_ms > 0:
                        poll_interval = max(2.0, interval_ms / 1000.0)

                    for item in data.get("items", []):
                        if not self.running:
                            break
                        snippet = item.get("snippet", {})
                        if snippet.get("type") != "textMessageEvent":
                            continue
                        author = item.get("authorDetails", {}).get("displayName", "ゲスト")
                        msg = snippet.get("displayMessage", "").strip()
                        if msg:
                            line = f"{author} さん、{msg}"
                            self.set_status(f"読上: {line[:35]}")
                            self._speak(line)
                else:
                    self.set_status(f"APIエラー: {chat_res.status_code}")

                time.sleep(poll_interval)

        except Exception as e:
            self.set_status(f"エラー: {e}")
            Clock.schedule_once(lambda dt: self.stop_reading(None), 0)


if __name__ == "__main__":
    ChatReaderApp().run()
