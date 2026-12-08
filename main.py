import re
import threading
import time
import requests

from kivy.app import App
from kivy.clock import Clock
from kivy.graphics import Color, Line, Rectangle
from kivy.uix.behaviors import DragBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.label import Label
from kivy.uix.modalview import ModalView
from kivy.uix.screenmanager import FadeTransition, Screen, ScreenManager
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

from jnius import autoclass, cast, PythonJavaClass, java_method

# ここに自分のYouTube Data API v3キーを入れる
API_KEY = "AIzaSyAL5-LahvW-T2tLsBqjL7fM2tvuuC2FRbM"

# Android API クラス
try:
    PythonActivity = autoclass("org.kivy.android.PythonActivity")
    TextToSpeech = autoclass("android.speech.tts.TextToSpeech")
    Locale = autoclass("java.util.Locale")
    Settings = autoclass("android.provider.Settings")
    Uri = autoclass("android.net.Uri")
    Intent = autoclass("android.content.Intent")
    Build = autoclass("android.os.Build")
    ANDROID_AVAILABLE = True
except Exception:
    ANDROID_AVAILABLE = False


class TtsInitListener(PythonJavaClass):
    __javainterfaces__ = ["android/speech/tts/TextToSpeech$OnInitListener"]

    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    @java_method("(I)V")
    def onInit(self, status):
        self.callback(ANDROID_AVAILABLE and status == TextToSpeech.SUCCESS)


def extract_video_id(url_or_id: str) -> str:
    text = url_or_id.strip()
    m = re.search(r"(?:v=|/live/|youtu\.be/|/shorts/)([A-Za-z0-9_-]{11})", text)
    return m.group(1) if m else text


def fetch_live_chat_id(api_key: str, video_id: str):
    res = requests.get(
        "https://www.googleapis.com/youtube/v3/videos",
        params={"part": "liveStreamingDetails", "id": video_id, "key": api_key},
        timeout=8,
    )
    res.raise_for_status()
    items = res.json().get("items", [])
    if not items:
        return None
    return items[0].get("liveStreamingDetails", {}).get("activeLiveChatId")


def fetch_chat_messages(api_key: str, live_chat_id: str, page_token=None):
    params = {
        "liveChatId": live_chat_id,
        "part": "snippet,authorDetails",
        "maxResults": 20,
        "key": api_key,
    }
    if page_token:
        params["pageToken"] = page_token

    res = requests.get(
        "https://www.googleapis.com/youtube/v3/liveChat/messages",
        params=params,
        timeout=8,
    )
    res.raise_for_status()
    data = res.json()
    messages = []
    for item in data.get("items", []):
        snippet = item.get("snippet", {})
        if snippet.get("type") != "textMessageEvent":
            continue
        author = item.get("authorDetails", {}).get("displayName", "ゲスト")
        msg = snippet.get("displayMessage", "").strip()
        if msg:
            messages.append((author, msg))

    interval_ms = data.get("pollingIntervalMillis")
    interval_sec = max(3.0, interval_ms / 1000.0) if isinstance(interval_ms, (int, float)) and interval_ms > 0 else 5.0
    return messages, data.get("nextPageToken", page_token), interval_sec


class ResizeHandle(Widget):
    def __init__(self, target_box, **kwargs):
        super().__init__(**kwargs)
        self.target_box = target_box
        self.size_hint = (None, None)
        self.size = ("34dp", "34dp")
        with self.canvas:
            Color(0.2, 0.7, 1.0, 0.9)
            self.rect = Rectangle(pos=self.pos, size=self.size)
        self.bind(pos=self._update_canvas, size=self._update_canvas)

    def _update_canvas(self, *args):
        self.rect.pos = self.pos
        self.rect.size = self.size

    def on_touch_move(self, touch):
        if self.collide_point(*touch.pos):
            new_w = max(200, self.target_box.width + touch.dx)
            new_h = max(140, self.target_box.height - touch.dy)
            self.target_box.size = (new_w, new_h)
            self.target_box.y = max(0, self.target_box.y + touch.dy)
            return True
        return super().on_touch_move(touch)


class MovableChatBox(DragBehavior, BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.orientation = "vertical"
        self.size_hint = (None, None)
        self.size = ("320dp", "240dp")
        self.padding = 8
        self.spacing = 6
        with self.canvas.before:
            Color(0.06, 0.08, 0.12, 0.88)
            self.bg = Rectangle(pos=self.pos, size=self.size)
            Color(0.2, 0.7, 1.0, 0.9)
            self.border = Line(rectangle=(self.x, self.y, self.width, self.height), width=1.5)
        self.bind(pos=self._update_bg, size=self._update_bg)

    def _update_bg(self, *args):
        self.bg.pos = self.pos
        self.bg.size = self.size
        self.border.rectangle = (self.x, self.y, self.width, self.height)

    def on_touch_down(self, touch):
        if self.collide_point(*touch.pos):
            self.drag_rectangle = (self.x, self.y, self.width, self.height)
            self.drag_timeout = 10000000
            self.drag_distance = 0
        return super().on_touch_down(touch)


class FloatingChatOverlay(ModalView):
    """位置・サイズ変更可能なCHAT表示オーバーレイ"""
    def __init__(self, on_close_callback=None, **kwargs):
        super().__init__(**kwargs)
        self.auto_dismiss = False
        self.background_color = (0, 0, 0, 0)
        self.overlay_color = (0, 0, 0, 0)
        self.on_close_callback = on_close_callback

        container = FloatLayout()
        self.box = MovableChatBox(pos=(40, 260))

        header = BoxLayout(size_hint_y=None, height="32dp", spacing=6)
        header.add_widget(Label(text="CHAT（ドラッグ移動 / 右下サイズ変更）", font_size="12sp", halign="left"))
        btn_close = Button(text="×", size_hint_x=None, width="36dp", font_size="14sp")
        btn_close.bind(on_press=lambda *a: self.close_overlay())
        header.add_widget(btn_close)
        self.box.add_widget(header)

        self.scroll = ScrollView(do_scroll_x=False)
        self.chat_label = Label(
            text="チャット待機中...",
            size_hint_y=None,
            font_size="14sp",
            halign="left",
            valign="top",
            text_size=(290, None),
        )
        self.chat_label.bind(texture_size=self._update_label_height)
        self.box.bind(width=self._update_text_width)
        self.scroll.add_widget(self.chat_label)
        self.box.add_widget(self.scroll)

        footer = BoxLayout(size_hint_y=None, height="34dp")
        footer.add_widget(Widget())
        self.resize_handle = ResizeHandle(self.box)
        footer.add_widget(self.resize_handle)
        self.box.add_widget(footer)

        container.add_widget(self.box)
        self.add_widget(container)

    def _update_text_width(self, instance, value):
        self.chat_label.text_size = (max(120, value - 24), None)

    def _update_label_height(self, instance, value):
        self.chat_label.height = value[1] + 10

    def append_chat(self, author: str, message: str):
        def _do(dt):
            current = self.chat_label.text
            if current == "チャット待機中...":
                current = ""
            lines = (current + f"\n{author}: {message}").strip().splitlines()[-40:]
            self.chat_label.text = "\n".join(lines)
            self.scroll.scroll_y = 0

        Clock.schedule_once(_do, 0)

    def close_overlay(self):
        self.dismiss()
        if self.on_close_callback:
            self.on_close_callback()


class WelcomeScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        layout = BoxLayout(orientation="vertical", padding=28, spacing=18)
        layout.add_widget(Widget(size_hint_y=0.2))
        layout.add_widget(Label(text="welcome to Live listen！", font_size="26sp", size_hint_y=None, height="52dp"))
        layout.add_widget(Label(text="your name:", font_size="18sp", halign="left", size_hint_y=None, height="32dp"))

        self.name_input = TextInput(
            hint_text="名前を入力",
            multiline=False,
            size_hint_y=None,
            height="54dp",
            font_size="18sp",
        )
        layout.add_widget(self.name_input)

        btn_next = Button(text="next", size_hint_y=None, height="56dp", font_size="20sp")
        btn_next.bind(on_press=self.on_next)
        layout.add_widget(btn_next)
        layout.add_widget(Widget(size_hint_y=0.3))
        self.add_widget(layout)

    def on_next(self, instance):
        name = self.name_input.text.strip()
        app = App.get_running_app()
        app.user_name = name if name else "ゲスト"
        if name == "harugames":
            self.manager.current = "haru_intro"
        else:
            app.speak(f"こんにちは。{app.user_name}さん。")
            self.manager.current = "home"


class HaruIntroScreen(Screen):
    """真っ暗画面で1文ずつタイプライター表示→消去→ホーム遷移"""
    LINES = [
        "こんにちは。harugamesさん。",
        "貴方のことは、聞いています。",
        "ライブ、お疲れ様です！",
        "これからも、頑張ってください！",
    ]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        with self.canvas.before:
            Color(0, 0, 0, 1)
            self.bg = Rectangle(pos=self.pos, size=self.size)
        self.bind(pos=self._sync_bg, size=self._sync_bg)

        self.label = Label(
            text="",
            color=(1, 1, 1, 1),
            font_size="24sp",
            halign="center",
            valign="middle",
        )
        self.label.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0] - 40, None)))
        self.add_widget(self.label)
        self._line_idx = 0
        self._char_idx = 0
        self._ev = None

    def _sync_bg(self, *args):
        self.bg.pos = self.pos
        self.bg.size = self.size

    def on_enter(self):
        self._line_idx = 0
        self._char_idx = 0
        self.label.text = ""
        self._start_line()

    def on_leave(self):
        if self._ev:
            self._ev.cancel()
            self._ev = None

    def _start_line(self):
        if self._line_idx >= len(self.LINES):
            self.manager.current = "home"
            return
        self._char_idx = 0
        self.label.text = ""
        self._ev = Clock.schedule_interval(self._type_step, 0.08)

    def _type_step(self, dt):
        target = self.LINES[self._line_idx]
        if self._char_idx < len(target):
            self._char_idx += 1
            self.label.text = target[: self._char_idx]
            return True
        else:
            if self._ev:
                self._ev.cancel()
            Clock.schedule_once(self._clear_line, 1.0)
            return False

    def _clear_line(self, dt):
        self.label.text = ""
        self._line_idx += 1
        Clock.schedule_once(lambda _dt: self._start_line(), 0.35)


class HomeScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        layout = BoxLayout(orientation="vertical", padding=28, spacing=20)
        layout.add_widget(Label(text="ホーム画面", font_size="24sp", size_hint_y=None, height="48dp"))

        btn_read = Button(text="livechat読み上げ", size_hint_y=None, height="72dp", font_size="20sp")
        btn_read.bind(on_press=lambda *a: setattr(self.manager, "current", "read_mode"))
        layout.add_widget(btn_read)

        btn_view = Button(text="livechat見", size_hint_y=None, height="72dp", font_size="20sp")
        btn_view.bind(on_press=lambda *a: setattr(self.manager, "current", "view_mode"))
        layout.add_widget(btn_view)

        btn_back = Button(text="名前変更へ戻る", size_hint_y=None, height="48dp", font_size="16sp")
        btn_back.bind(on_press=lambda *a: setattr(self.manager, "current", "welcome"))
        layout.add_widget(btn_back)
        self.add_widget(layout)


class ReadChatScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.running = False

        layout = BoxLayout(orientation="vertical", padding=24, spacing=14)
        layout.add_widget(Label(text="livechat読み上げ", font_size="22sp", size_hint_y=None, height="44dp"))
        layout.add_widget(Label(text="liveURLをご記入ください。", font_size="16sp", halign="left", size_hint_y=None, height="30dp"))

        self.url_input = TextInput(
            hint_text="https://youtube.com/live/...",
            multiline=False,
            size_hint_y=None,
            height="54dp",
            font_size="16sp",
        )
        layout.add_widget(self.url_input)

        btn_row = BoxLayout(size_hint_y=None, height="56dp", spacing=12)
        self.btn_start = Button(text="START", font_size="18sp")
        self.btn_start.bind(on_press=self.start_read)
        self.btn_stop = Button(text="STOP", font_size="18sp", disabled=True)
        self.btn_stop.bind(on_press=self.stop_read)
        btn_row.add_widget(self.btn_start)
        btn_row.add_widget(self.btn_stop)
        layout.add_widget(btn_row)

        self.status_label = Label(text="待機中", font_size="15sp")
        layout.add_widget(self.status_label)

        btn_home = Button(text="ホーム画面へ", size_hint_y=None, height="48dp", font_size="16sp")
        btn_home.bind(on_press=self._go_home)
        layout.add_widget(btn_home)
        self.add_widget(layout)

    def _go_home(self, instance):
        self.stop_read(None)
        self.manager.current = "home"

    def set_status(self, text):
        Clock.schedule_once(lambda dt: setattr(self.status_label, "text", text), 0)

    def start_read(self, instance):
        if self.running:
            return
        if not API_KEY or API_KEY == "ここに自分のAPIキーを入れる":
            self.set_status("main.py に API_KEY を設定してください")
            return
        video_id = extract_video_id(self.url_input.text)
        if not video_id:
            self.set_status("liveURLをご記入ください。")
            return

        self.running = True
        self.btn_start.disabled = True
        self.btn_stop.disabled = False
        self.set_status("読み上げ開始中...")
        threading.Thread(target=self._loop, args=(video_id,), daemon=True).start()

    def stop_read(self, instance):
        self.running = False
        self.btn_start.disabled = False
        self.btn_stop.disabled = True
        app = App.get_running_app()
        if app.tts and app.tts_ready:
            try:
                app.tts.stop()
            except Exception:
                pass
        self.set_status("停止中")

    def _loop(self, video_id):
        app = App.get_running_app()
        try:
            chat_id = fetch_live_chat_id(API_KEY, video_id)
            if not chat_id:
                self.set_status("ライブチャットが見つかりません")
                Clock.schedule_once(lambda dt: self.stop_read(None), 0)
                return

            self.set_status("読み上げ中（軽量モード）...")
            page_token = None
            while self.running:
                msgs, page_token, interval = fetch_chat_messages(API_KEY, chat_id, page_token)
                for author, msg in msgs:
                    if not self.running:
                        break
                    app.speak(f"{author}さん、{msg}")
                time.sleep(interval)
        except Exception as e:
            self.set_status(f"エラー: {e}")
            Clock.schedule_once(lambda dt: self.stop_read(None), 0)


class ViewChatScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.running = False
        self.overlay = None

        layout = BoxLayout(orientation="vertical", padding=24, spacing=14)
        layout.add_widget(Label(text="livechat見", font_size="22sp", size_hint_y=None, height="44dp"))
        layout.add_widget(Label(text="liveURLをご記入ください。", font_size="16sp", halign="left", size_hint_y=None, height="30dp"))

        self.url_input = TextInput(
            hint_text="https://youtube.com/live/...",
            multiline=False,
            size_hint_y=None,
            height="54dp",
            font_size="16sp",
        )
        layout.add_widget(self.url_input)

        btn_row = BoxLayout(size_hint_y=None, height="56dp", spacing=12)
        self.btn_start = Button(text="START", font_size="18sp")
        self.btn_start.bind(on_press=self.start_view)
        self.btn_stop = Button(text="STOP", font_size="18sp", disabled=True)
        self.btn_stop.bind(on_press=self.stop_view)
        btn_row.add_widget(self.btn_start)
        btn_row.add_widget(self.btn_stop)
        layout.add_widget(btn_row)

        self.status_label = Label(text="待機中", font_size="15sp")
        layout.add_widget(self.status_label)

        btn_home = Button(text="ホーム画面へ", size_hint_y=None, height="48dp", font_size="16sp")
        btn_home.bind(on_press=self._go_home)
        layout.add_widget(btn_home)
        self.add_widget(layout)

    def _go_home(self, instance):
        self.stop_view(None)
        self.manager.current = "home"

    def set_status(self, text):
        Clock.schedule_once(lambda dt: setattr(self.status_label, "text", text), 0)

    def _ensure_overlay_permission(self):
        if not ANDROID_AVAILABLE:
            return True
        try:
            if Build.VERSION.SDK_INT >= 23:
                activity = PythonActivity.mActivity
                if not Settings.canDrawOverlays(activity):
                    intent = Intent(
                        Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                        Uri.parse(f"package:{activity.getPackageName()}"),
                    )
                    activity.startActivity(intent)
                    self.set_status("「他のアプリの上に重ねて表示」を許可後、再度STARTを押してください")
                    return False
        except Exception as e:
            self.set_status(f"権限確認エラー: {e}")
        return True

    def start_view(self, instance):
        if self.running:
            return
        if not API_KEY or API_KEY == "ここに自分のAPIキーを入れる":
            self.set_status("main.py に API_KEY を設定してください")
            return
        video_id = extract_video_id(self.url_input.text)
        if not video_id:
            self.set_status("liveURLをご記入ください。")
            return
        if not self._ensure_overlay_permission():
            return

        self.running = True
        self.btn_start.disabled = True
        self.btn_stop.disabled = False

        if not self.overlay:
            self.overlay = FloatingChatOverlay(on_close_callback=lambda: self.stop_view(None))
        self.overlay.open()
        self.set_status("CHAT表示中（移動・サイズ変更可能）")
        threading.Thread(target=self._loop, args=(video_id,), daemon=True).start()

    def stop_view(self, instance):
        self.running = False
        self.btn_start.disabled = False
        self.btn_stop.disabled = True
        if self.overlay:
            try:
                self.overlay.dismiss()
            except Exception:
                pass
        self.set_status("停止中")

    def _loop(self, video_id):
        try:
            chat_id = fetch_live_chat_id(API_KEY, video_id)
            if not chat_id:
                self.set_status("ライブチャットが見つかりません")
                Clock.schedule_once(lambda dt: self.stop_view(None), 0)
                return

            page_token = None
            while self.running:
                msgs, page_token, interval = fetch_chat_messages(API_KEY, chat_id, page_token)
                for author, msg in msgs:
                    if not self.running:
                        break
                    if self.overlay:
                        self.overlay.append_chat(author, msg)
                time.sleep(interval)
        except Exception as e:
            self.set_status(f"エラー: {e}")
            Clock.schedule_once(lambda dt: self.stop_view(None), 0)


class LiveListenApp(App):
    def build(self):
        self.user_name = "ゲスト"
        self.tts_ready = False
        self.tts = None
        self._init_tts()

        sm = ScreenManager(transition=FadeTransition(duration=0.25))
        sm.add_widget(WelcomeScreen(name="welcome"))
        sm.add_widget(HaruIntroScreen(name="haru_intro"))
        sm.add_widget(HomeScreen(name="home"))
        sm.add_widget(ReadChatScreen(name="read_mode"))
        sm.add_widget(ViewChatScreen(name="view_mode"))
        return sm

    def _init_tts(self):
        if not ANDROID_AVAILABLE:
            return
        try:
            def on_inited(ok):
                if ok and self.tts:
                    self.tts.setLanguage(Locale.JAPAN)
                    self.tts.setSpeechRate(1.1)
                    self.tts_ready = True

            self._tts_listener = TtsInitListener(on_inited)
            self.tts = TextToSpeech(PythonActivity.mActivity, self._tts_listener)
        except Exception:
            self.tts_ready = False

    def speak(self, text: str):
        if ANDROID_AVAILABLE and self.tts and self.tts_ready:
            try:
                self.tts.speak(text, TextToSpeech.QUEUE_ADD, None, None)
            except Exception:
                pass


if __name__ == "__main__":
    LiveListenApp().run()
