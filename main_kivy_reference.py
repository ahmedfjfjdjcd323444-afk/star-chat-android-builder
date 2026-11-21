# -*- coding: utf-8 -*-
"""
Star Chat Android - واجهة Kivy (استبدال كامل لواجهات wx)
الجلسة: دخول/تسجيل عبر Supabase (نفس آلية الويندوز)
المحادثات: جماعية وخاصة مع Realtime + رد على رسالة + رسائل صوتية
الصوت: MediaRecorder (أندرويد) بدل sounddevice+ffmpeg
التحديث: مستودع GitHub + version.json مثل الويندوز، مع تثبيت APK تلقائي
"""

import os
import time
import uuid
import json
import threading

from kivy.app import App
from kivy.uix.screenmanager import ScreenManager, Screen
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.textinput import TextInput
from kivy.uix.scrollview import ScrollView
from kivy.uix.gridlayout import GridLayout
from kivy.uix.spinner import Spinner
from kivy.uix.popup import Popup
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.core.audio import SoundLoader

from starchat_backend import (
    APP_VERSION,
    extract_file_url as backend_extract_file_url,
    SUPABASE_URL,
    SUPABASE_KEY,
    SettingsStore,
    set_language,
    get_language,
    TR,
    display_text,
    login as backend_login,
    signup as backend_signup,
    refresh_session,
    SupabaseAPI,
    load_friends_and_requests,
    search_users,
    send_friend_request,
    answer_friend_request,
    get_my_profile,
    save_display_name,
    fetch_group_messages,
    send_group_text,
    fetch_private_messages,
    send_private_text,
    delete_private_for_me,
    delete_private_for_everyone,
    voice_message_payload,
    upload_voice_to_supabase,
    voice_download_url,
    upload_file_for_starchat,
    download_file,
    extract_file_url,
    get_message_preview_text,
    format_local_time,
    RealtimeClient,
    check_for_update,
    download_update_apk,
)

try:
    from jnius import autoclass, jarray
    from android.permissions import request_permissions, Permission
    from android import activity as android_activity
    ANDROID = True
except Exception:
    autoclass = None
    jarray = None
    android_activity = None
    ANDROID = False

PICK_FILE_REQUEST_CODE = 4213
RESULT_OK = -1


def dt_call(callback, *args):
    """استدعاء آمن للواجهة من أي خيط عمل."""
    Clock.schedule_once(lambda dt: callback(*args), 0)


def ui_label(text, **kwargs):
    return Label(
        text=display_text(text),
        halign="left" if get_language() == "en" else "right",
        **kwargs
    )


def ui_button(text, **kwargs):
    return Button(text=display_text(text), **kwargs)


def ui_input(hint=None, **kwargs):
    inp = TextInput(**kwargs)
    if hint:
        inp.hint_text = display_text(hint)
    return inp


class MessageRow(Button):
    """زر رسالة مع ارتفاع تلقائي حسب النص."""

    def __init__(self, text, msg=None, **kwargs):
        super().__init__(text=display_text(text), size_hint_y=None, **kwargs)
        self.msg = msg
        self.halign = "left" if get_language() == "en" else "right"
        self.text_size = (Window.width - 48, None)
        self.bind(texture_size=self._fit_height)

    def _fit_height(self, instance, value):
        self.height = max(44, value[1] + 18)


class StarChatApp(App):

    title = f"Star Chat {APP_VERSION}"

    # ========================================================
    # البناء والجلسة
    # ========================================================

    def build(self):
        self.store = SettingsStore(self.user_data_dir)
        set_language(self.store.get("app_language", "ar"))
        self.access_token = self.store.get("access_token")
        self.refresh_token = self.store.get("refresh_token")
        self.user_id = self.store.get("user_id")
        self.username = self.store.get("username") or ""
        self.display_name = self.store.get("display_name") or ""

        self.api = None
        self.group_realtime = None
        self.private_realtime = None
        self.current_friend = None
        self.reply_target = None
        self.recorder = None
        self.recording = False
        self.rec_seconds = 0
        self.rec_path = None
        self.poll_timer = None

        self.root_manager = ScreenManager()

        if self.refresh_token:
            dt_call(lambda: self.set_status(TR("جاري استعادة الجلسة...")))
            threading.Thread(target=self.try_restore_session, daemon=True).start()

        self.build_login_screen()
        return self.root_manager

    def try_restore_session(self):
        try:
            data = refresh_session(self.refresh_token)
        except Exception:
            data = None
        if data and data.get("access_token"):
            self.apply_session(data)
            dt_call(self.enter_main)
        else:
            dt_call(lambda: self.set_status(TR("أدخل بيانات الدخول للبدء")))

    def apply_session(self, data):
        user = data.get("user") or {}
        meta = user.get("user_metadata") or {}
        self.access_token = data.get("access_token")
        self.refresh_token = data.get("refresh_token")
        self.user_id = user.get("id") or self.user_id
        self.username = meta.get("username") or self.username
        self.display_name = meta.get("full_name") or self.display_name
        self.api = SupabaseAPI(self.access_token)
        self.store.set("access_token", self.access_token)
        self.store.set("refresh_token", self.refresh_token)
        self.store.set("user_id", self.user_id)
        self.store.set("username", self.username)
        self.store.set("display_name", self.display_name)

    # ========================================================
    # شاشة الدخول/التسجيل
    # ========================================================

    def build_login_screen(self):
        screen = Screen(name="login")
        root = BoxLayout(orientation="vertical", padding=16, spacing=8)

        root.add_widget(ui_label(
            f"{TR('مرحباً بك في Star Chat (الإصدار ')}{APP_VERSION})",
            bold=True, size_hint_y=None, height=36
        ))
        self.status_label = ui_label("", size_hint_y=None, height=30)
        root.add_widget(self.status_label)

        root.add_widget(ui_label(TR("اسم المستخدم أو البريد الإلكتروني"),
                                 size_hint_y=None, height=26))
        self.login_identifier = ui_input(
            hint=TR("اسم المستخدم أو البريد الإلكتروني"), multiline=False,
            size_hint_y=None, height=44
        )
        root.add_widget(self.login_identifier)

        root.add_widget(ui_label(TR("كلمة المرور"), size_hint_y=None, height=26))
        self.login_password = ui_input(
            hint=TR("كلمة المرور"), password=True, multiline=False,
            size_hint_y=None, height=44
        )
        root.add_widget(self.login_password)

        self.login_button = ui_button(TR("تسجيل الدخول"), size_hint_y=None, height=52)
        self.login_button.bind(on_press=self.on_login_pressed)
        root.add_widget(self.login_button)

        root.add_widget(ui_label("――――――――――――――", size_hint_y=None, height=16))
        self.btn_show_register = ui_button(
            TR("إنشاء حساب جديد"), size_hint_y=None, height=44
        )
        self.btn_show_register.bind(on_press=self.toggle_register)
        root.add_widget(self.btn_show_register)

        self.register_box = BoxLayout(orientation="vertical", spacing=6,
                                      size_hint_y=None, height=0)
        self.reg_username = ui_input(hint=TR("اسم المستخدم"), multiline=False)
        self.reg_name = ui_input(hint=TR("الاسم الكامل"), multiline=False)
        self.reg_email = ui_input(hint=TR("البريد الإلكتروني"), multiline=False)
        self.reg_password = ui_input(hint=TR("كلمة المرور"), password=True, multiline=False)
        self.reg_confirm = ui_input(hint=TR("تأكيد كلمة المرور"), password=True, multiline=False)
        self.register_submit = ui_button(TR("إنشاء الحساب"), size_hint_y=None, height=48)
        self.register_submit.bind(on_press=self.on_register_pressed)
        for widget in (self.reg_username, self.reg_name, self.reg_email,
                       self.reg_password, self.reg_confirm):
            widget.size_hint_y = None
            widget.height = 42
            self.register_box.add_widget(widget)
        self.register_box.add_widget(self.register_submit)
        root.add_widget(self.register_box)

        screen.add_widget(root)
        self.root_manager.add_widget(screen)
        self.login_screen = screen

    def set_status(self, text):
        try:
            self.status_label.text = display_text(text)
        except Exception:
            pass

    def toggle_register(self, *args):
        if self.register_box.height > 0:
            self.register_box.height = 0
            self.btn_show_register.text = display_text(TR("إنشاء حساب جديد"))
        else:
            self.register_box.height = 290
            self.btn_show_register.text = display_text(TR("إخفاء التسجيل"))

    def on_login_pressed(self, *args):
        identifier = (self.login_identifier.text or "").strip()
        password = self.login_password.text or ""
        if not identifier or not password:
            self.set_status(TR("يرجى إدخال اسم المستخدم أو البريد الإلكتروني وكلمة المرور."))
            return
        self.login_button.disabled = True
        self.set_status(TR("جاري تسجيل الدخول..."))

        def worker():
            try:
                data = backend_login(identifier, password)
            except Exception as exc:
                dt_call(self.on_login_error, str(exc))
                return
            self.apply_session(data)
            dt_call(self.enter_main)

        threading.Thread(target=worker, daemon=True).start()

    def on_login_error(self, error):
        self.login_button.disabled = False
        self.set_status(error)

    def on_register_pressed(self, *args):
        username = (self.reg_username.text or "").strip()
        name = (self.reg_name.text or "").strip()
        email = (self.reg_email.text or "").strip()
        password = self.reg_password.text or ""
        confirm = self.reg_confirm.text or ""
        if not username or not name or not email or not password:
            self.set_status(TR("يرجى تعبئة جميع الحقول."))
            return
        if " " in username or len(username) < 3:
            self.set_status(TR("اسم المستخدم لا يمكن أن يحتوي على مسافات."))
            return
        if len(password) < 8:
            self.set_status(TR("كلمة المرور يجب أن تكون 8 أحرف فأكثر"))
            return
        if password != confirm:
            self.set_status(TR("كلمتا المرور غير متطابقتين."))
            return
        self.register_submit.disabled = True
        self.set_status(TR("جاري إنشاء الحساب..."))

        def worker():
            try:
                backend_signup(email, password, username, name)
                data = backend_login(username, password)
            except Exception as exc:
                dt_call(lambda: (
                    setattr(self.register_submit, "disabled", False),
                    self.set_status(str(exc)),
                ))
                return
            self.apply_session(data)
            dt_call(self.enter_main)

        threading.Thread(target=worker, daemon=True).start()

    # ========================================================
    # الشاشة الرئيسية (جماعية / أصدقاء / خاصة / إعدادات)
    # ========================================================

    def enter_main(self, *args):
        self.root_manager.switch_to(self.build_main_screen())
        dt_call(self.refresh_group_messages)
        self.start_group_realtime()
        self.start_polling()
        # فحص التحديثات تلقائياً عند الدخول (نفس آلية نسخة الويندوز)
        Clock.schedule_once(lambda dt: self.auto_check_update(), 6)

    def build_main_screen(self):
        screen = Screen(name="main")
        root = BoxLayout(orientation="vertical", spacing=4, padding=4)

        self.main_status = ui_label("", size_hint_y=None, height=22)
        root.add_widget(self.main_status)

        self.content_manager = ScreenManager()

        # ---- المحادثة الجماعية ----
        self.group_screen = Screen(name="group")
        gs = BoxLayout(orientation="vertical", spacing=4, padding=4)
        self.group_scroll = ScrollView()
        self.group_list = GridLayout(cols=1, size_hint_y=None, spacing=4)
        self.group_list.bind(minimum_height=self.group_list.setter("minimum_height"))
        self.group_scroll.add_widget(self.group_list)
        gs.add_widget(self.group_scroll)
        gs.add_widget(self.build_reply_bar())
        gs.add_widget(self.build_input_row())
        self.group_screen.add_widget(gs)
        self.content_manager.add_widget(self.group_screen)

        # ---- الأصدقاء ----
        self.friends_screen = Screen(name="friends")
        self.friends_screen.add_widget(self.build_friends_view())
        self.content_manager.add_widget(self.friends_screen)

        # ---- المحادثة الخاصة ----
        self.chat_screen = Screen(name="chat")
        cs = BoxLayout(orientation="vertical", spacing=4, padding=4)
        self.chat_title = ui_label("", bold=True, size_hint_y=None, height=30)
        cs.add_widget(self.chat_title)
        self.chat_scroll = ScrollView()
        self.chat_list = GridLayout(cols=1, size_hint_y=None, spacing=4)
        self.chat_list.bind(minimum_height=self.chat_list.setter("minimum_height"))
        self.chat_scroll.add_widget(self.chat_list)
        cs.add_widget(self.chat_scroll)
        cs.add_widget(self.build_reply_bar())
        cs.add_widget(self.build_input_row(private=True))
        self.chat_screen.add_widget(cs)
        self.content_manager.add_widget(self.chat_screen)

        # ---- الإعدادات ----
        self.settings_screen = Screen(name="settings")
        self.settings_screen.add_widget(self.build_settings_view())
        self.content_manager.add_widget(self.settings_screen)

        root.add_widget(self.content_manager)

        nav = BoxLayout(size_hint_y=None, height=54, spacing=4)
        for name, label in (
            ("group", TR("المحادثات")),
            ("friends", TR("الأصدقاء")),
            ("chat", TR("المحادثة الخاصة")),
            ("settings", TR("الإعدادات")),
        ):
            btn = ui_button(label)
            btn.bind(on_press=lambda inst, target=name: self.switch_tab(target))
            nav.add_widget(btn)
        root.add_widget(nav)

        screen.add_widget(root)
        self.root_manager.add_widget(screen)
        self.main_screen = screen
        self.current_friend = None
        return screen

    def switch_tab(self, target):
        self.content_manager.current = target
        if target == "friends":
            self.refresh_friends()
        elif target == "group":
            self.refresh_group_messages()

    def build_reply_bar(self):
        bar = BoxLayout(orientation="horizontal", size_hint_y=None, height=40, spacing=4)
        self.reply_label = ui_label("", size_hint_y=None, height=40)
        cancel = ui_button(TR("إلغاء الرد"), size_hint_x=None, width=110,
                           size_hint_y=None, height=40)
        cancel.bind(on_press=lambda *a: self.clear_reply())
        self.cancel_reply_btn = cancel
        bar.add_widget(self.reply_label)
        bar.add_widget(cancel)
        cancel.hide = True
        self.reply_label.hide = True
        self._cancel_btn = cancel
        return bar

    def build_input_row(self, private=False):
        row = BoxLayout(orientation="horizontal", size_hint_y=None, height=52, spacing=4)
        if private:
            self.private_input = ui_input(hint=TR("اكتب رسالة واضغط الإرسال"), multiline=False)
            self.private_input.bind(on_text_validate=self.send_private_message)
            row.add_widget(self.private_input)
            self.private_send = ui_button(TR("إرسال"), size_hint_x=None, width=90)
            self.private_send.bind(on_press=self.send_private_message)
            row.add_widget(self.private_send)
        else:
            self.group_input = ui_input(hint=TR("اكتب رسالة واضغط الإرسال"), multiline=False)
            self.group_input.bind(on_text_validate=self.send_group_message)
            row.add_widget(self.group_input)
            self.group_send = ui_button(TR("إرسال"), size_hint_x=None, width=90)
            self.group_send.bind(on_press=self.send_group_message)
            row.add_widget(self.group_send)
        attach = ui_button("📎 ملف", size_hint_x=None, width=100)
        attach.bind(on_press=self.on_attach_file)
        row.add_widget(attach)
        mic = ui_button("🎙 تسجيل", size_hint_x=None, width=110)
        mic.bind(on_press=self.toggle_recording)
        row.add_widget(mic)
        self.mic_button = mic
        return row

    def set_main_status(self, text):
        try:
            self.main_status.text = display_text(text)
        except Exception:
            pass

    def start_polling(self):
        if self.poll_timer:
            self.poll_timer.cancel()
        self.poll_timer = Clock.schedule_interval(
            lambda dt: self.background_refresh(), 20
        )

    def background_refresh(self):
        if not self.api:
            return
        current = self.content_manager.current
        if current == "group":
            self.refresh_group_messages()
        elif current == "chat" and self.current_friend:
            self.refresh_private_messages()

    # ========================================================
    # المحادثة الجماعية
    # ========================================================

    def refresh_group_messages(self, *args):
        if not self.api:
            return

        def worker():
            try:
                rows = fetch_group_messages(self.api)
                dt_call(self.render_group_messages, rows)
            except Exception as exc:
                dt_call(self.set_main_status, str(exc)[:120])

        threading.Thread(target=worker, daemon=True).start()

    def render_group_messages(self, rows):
        self.group_messages = rows or []
        self.group_list.clear_widgets()
        sender_names = {}
        for msg in self.group_messages:
            sender_id = msg.get("sender_id")
            if sender_id == self.user_id:
                sender = TR("أنت")
            else:
                sender = sender_names.get(sender_id) or self.get_sender_name(sender_id) or "…"
                if not sender_names.get(sender_id):
                    sender_names[sender_id] = sender
            text = self.format_message_text(msg, sender)
            row = MessageRow(text, msg=msg)
            row.bind(on_press=lambda inst, m=msg: self.show_message_actions(
                m, private=False
            ))
            self.group_list.add_widget(row)
        self.group_scroll.scroll_y = 0

    def get_sender_name(self, sender_id):
        if not self.api or not sender_id:
            return None
        try:
            rows = self.api.call("GET", "profiles", {
                "select": "id,username,display_name",
                "id": f"eq.{sender_id}",
            })
            if rows:
                return rows[0].get("display_name") or rows[0].get("username")
        except Exception:
            pass
        return None

    def format_message_text(self, msg, sender):
        message_type = msg.get("message_type", "text")
        if message_type == "voice":
            duration = msg.get("voice_duration_ms")
            if duration:
                seconds = int(duration / 1000)
                content = f"🔊 [{TR('رسالة صوتية')} {seconds // 60:02d}:{seconds % 60:02d}]"
            else:
                content = f"🔊 [{TR('رسالة صوتية')}]"
        elif message_type == "file":
            file_name = msg.get("file_name") or msg.get("message_text") or "ملف"
            content = f"📎 {file_name}"
        else:
            content = msg.get("message_text") or msg.get("body") or ""
        time_text = format_local_time(msg.get("created_at"))
        reply_name = msg.get("reply_to_name") or ""
        if reply_name:
            reply_body = (msg.get("reply_to_body") or "").replace("\n", " ")
            return (
                f"{sender} [{time_text}] {TR('رد على')} {reply_name}:\n"
                f"{content}\n"
                f"↩ {TR('الرسالة الأصلية:')} {reply_name}: {reply_body[:80]}"
            )
        return f"{sender} [{time_text}]: {content}"

    def send_group_message(self, *args):
        text = (self.group_input.text or "").strip()
        if not text or not self.api:
            return
        self.group_input.text = ""
        reply_payload = dict(self.get_reply_payload())
        dt_call(self.clear_reply)

        def worker():
            try:
                send_group_text(self.api, self.user_id, text, reply_payload or None)
                dt_call(self.refresh_group_messages)
                dt_call(self.set_main_status, TR("تم الإرسال"))
            except Exception as exc:
                dt_call(self.set_main_status, str(exc)[:200])

        threading.Thread(target=worker, daemon=True).start()

    def start_group_realtime(self):
        if self.group_realtime:
            self.group_realtime.stop()
        self.group_realtime = RealtimeClient(
            self.access_token,
            "realtime:public:messages",
            "messages",
            on_change=lambda m: dt_call(self.refresh_group_messages),
            on_status=lambda s: dt_call(self.set_main_status, s),
        )
        self.group_realtime.start()

    # ========================================================
    # الأصدقاء
    # ========================================================

    def build_friends_view(self):
        root = BoxLayout(orientation="vertical", spacing=6, padding=6)

        root.add_widget(ui_label(TR("الأصدقاء المقبولون"), bold=True,
                                 size_hint_y=None, height=28))
        self.friends_scroll = ScrollView(size_hint_y=0.35)
        self.friends_list = GridLayout(cols=1, size_hint_y=None, spacing=3)
        self.friends_list.bind(minimum_height=self.friends_list.setter("minimum_height"))
        self.friends_scroll.add_widget(self.friends_list)
        root.add_widget(self.friends_scroll)

        root.add_widget(ui_label(TR("طلبات الصداقة الواردة"), bold=True,
                                 size_hint_y=None, height=28))
        self.requests_scroll = ScrollView(size_hint_y=0.2)
        self.requests_list = GridLayout(cols=1, size_hint_y=None, spacing=3)
        self.requests_list.bind(minimum_height=self.requests_list.setter("minimum_height"))
        self.requests_scroll.add_widget(self.requests_list)
        root.add_widget(self.requests_scroll)

        root.add_widget(ui_label(TR("البحث عن أشخاص"), bold=True,
                                 size_hint_y=None, height=28))
        search_row = BoxLayout(size_hint_y=None, height=44, spacing=4)
        self.search_input = ui_input(hint=TR("اكتب الاسم أو اسم المستخدم"), multiline=False)
        self.search_input.bind(on_text_validate=self.on_search)
        search_row.add_widget(self.search_input)
        search_btn = ui_button(TR("بحث"), size_hint_x=None, width=90)
        search_btn.bind(on_press=self.on_search)
        search_row.add_widget(search_btn)
        root.add_widget(search_row)

        self.search_scroll = ScrollView(size_hint_y=0.35)
        self.search_list = GridLayout(cols=1, size_hint_y=None, spacing=3)
        self.search_list.bind(minimum_height=self.search_list.setter("minimum_height"))
        self.search_scroll.add_widget(self.search_list)
        root.add_widget(self.search_scroll)

        self.friends_data = []
        self.requests_data = []
        self.search_data = []
        return root

    def refresh_friends(self, *args):
        if not self.api:
            return

        def worker():
            try:
                friends, requests = load_friends_and_requests(self.api, self.user_id)
                dt_call(self.render_friends, friends, requests)
            except Exception as exc:
                dt_call(self.set_main_status, str(exc)[:120])

        threading.Thread(target=worker, daemon=True).start()

    def render_friends(self, friends, requests):
        self.friends_data = friends
        self.requests_data = requests
        self.friends_list.clear_widgets()
        for friend in friends:
            name = friend.get("display_name") or friend.get("username")
            btn = ui_button(f"👤 {name}", size_hint_y=None, height=48)
            btn.bind(on_press=lambda inst, f=friend: self.open_private_chat(f))
            self.friends_list.add_widget(btn)
        if not friends:
            self.friends_list.add_widget(
                ui_label(TR("ليس لديك أصدقاء حالياً."), size_hint_y=None, height=44)
            )
        self.requests_list.clear_widgets()
        for req in requests:
            name = req.get("display_name") or req.get("username")
            row = BoxLayout(size_hint_y=None, height=48, spacing=4)
            label = ui_label(f"🔔 {name}", size_hint_y=None, height=48)
            accept = ui_button(TR("قبول"), size_hint_x=None, width=90,
                               size_hint_y=None, height=48)
            accept.bind(on_press=lambda inst, r=req: self.answer_request(r, "accepted"))
            reject = ui_button(TR("رفض"), size_hint_x=None, width=90,
                               size_hint_y=None, height=48)
            reject.bind(on_press=lambda inst, r=req: self.answer_request(r, "rejected"))
            row.add_widget(label)
            row.add_widget(accept)
            row.add_widget(reject)
            self.requests_list.add_widget(row)
        if not requests:
            self.requests_list.add_widget(
                ui_label(TR("لا توجد طلبات صداقة واردة حالياً."),
                         size_hint_y=None, height=44)
            )

    def on_search(self, *args):
        term = (self.search_input.text or "").strip()
        if len(term) < 2 or not self.api:
            return

        def worker():
            try:
                rows = search_users(self.api, self.user_id, term)
                dt_call(self.render_search, rows)
            except Exception as exc:
                dt_call(self.set_main_status, str(exc)[:120])

        threading.Thread(target=worker, daemon=True).start()

    def render_search(self, rows):
        self.search_data = rows or []
        self.search_list.clear_widgets()
        for user in self.search_data:
            name = user.get("display_name") or user.get("username")
            uname = user.get("username") or ""
            btn = ui_button(f"👤 {name} ({uname})", size_hint_y=None, height=48)
            btn.bind(on_press=lambda inst, u=user: self.add_friend(u))
            self.search_list.add_widget(btn)
        if not self.search_data:
            self.search_list.add_widget(
                ui_label(TR("لا يوجد مستخدمون بهذا الاسم."),
                         size_hint_y=None, height=44)
            )

    def add_friend(self, user):
        def worker():
            try:
                send_friend_request(self.api, self.user_id, user["id"])
                dt_call(lambda: self.set_main_status(TR("تم إرسال طلب الصداقة.")))
                dt_call(self.refresh_friends)
            except Exception as exc:
                dt_call(lambda: self.set_main_status(str(exc)[:200]))

        threading.Thread(target=worker, daemon=True).start()

    def answer_request(self, req, status):
        def worker():
            try:
                answer_friend_request(self.api, req["id"], status)
                dt_call(self.refresh_friends)
            except Exception as exc:
                dt_call(lambda: self.set_main_status(str(exc)[:200]))

        threading.Thread(target=worker, daemon=True).start()

    # ========================================================
    # المحادثة الخاصة
    # ========================================================

    def open_private_chat(self, friend):
        if self.private_realtime:
            self.private_realtime.stop()
            self.private_realtime = None
        self.current_friend = friend
        self.reply_target = None
        self.chat_title.text = display_text(
            f"{TR('محادثة خاصة مع ')}{friend.get('display_name') or friend.get('username')}"
        )
        self.content_manager.current = "chat"
        self.refresh_private_messages()
        self.private_realtime = RealtimeClient(
            self.access_token,
            f"realtime:public:private_messages:{self.user_id}",
            "private_messages",
            server_filter=f"recipient_id.eq.{self.user_id}",
            on_change=lambda m: dt_call(self.refresh_private_messages),
            on_status=lambda s: dt_call(self.set_main_status, s),
        )
        self.private_realtime.start()

    def refresh_private_messages(self, *args):
        if not self.api or not self.current_friend:
            return
        friend_id = self.current_friend["friend_id"]

        def worker():
            try:
                rows = fetch_private_messages(self.api, self.user_id, friend_id)
                dt_call(self.render_private_messages, rows)
            except Exception as exc:
                dt_call(self.set_main_status, str(exc)[:120])

        threading.Thread(target=worker, daemon=True).start()

    def render_private_messages(self, rows):
        self.private_messages = rows or []
        self.chat_list.clear_widgets()
        for msg in self.private_messages:
            sender_id = msg.get("sender_id")
            if sender_id == self.user_id:
                sender = TR("أنت")
            else:
                sender = (self.current_friend.get("display_name")
                          or self.current_friend.get("username") or "?")
            text = self.format_message_text(msg, sender)
            row = MessageRow(text, msg=msg)
            row.bind(on_press=lambda inst, m=msg: self.show_message_actions(
                m, private=True
            ))
            self.chat_list.add_widget(row)
        self.chat_scroll.scroll_y = 0

    def send_private_message(self, *args):
        text = (self.private_input.text or "").strip()
        if not text or not self.api or not self.current_friend:
            return
        self.private_input.text = ""
        reply_payload = dict(self.get_reply_payload())
        dt_call(self.clear_reply)
        friend_id = self.current_friend["friend_id"]

        def worker():
            try:
                send_private_text(self.api, self.user_id, friend_id,
                                  text, reply_payload or None)
                dt_call(self.refresh_private_messages)
                dt_call(self.set_main_status, TR("تم الإرسال"))
            except Exception as exc:
                dt_call(self.set_main_status, str(exc)[:200])

        threading.Thread(target=worker, daemon=True).start()

    # ========================================================
    # إرفاق الملفات (Storage Access Framework - مثل الويندوز تماماً)
    # ========================================================

    def on_attach_file(self, *args):
        if not ANDROID or not self.api:
            self.set_main_status(TR("الإرفاق متاح على أندرويد بعد تسجيل الدخول"))
            return
        try:
            Intent = autoclass("android.content.Intent")
            String = autoclass("java.lang.String")
            PythonActivity = autoclass("org.kivy.android.PythonActivity")

            def on_result(request_code, result_code, intent):
                if request_code != PICK_FILE_REQUEST_CODE:
                    return
                if result_code != RESULT_OK or intent is None:
                    return
                try:
                    uri = intent.getData()
                except Exception:
                    uri = None
                if uri is not None:
                    Clock.schedule_once(lambda dt: self.copy_picked_uri(uri), 0)

            android_activity.bind(on_activity_result=on_result)

            chooser_intent = Intent.createChooser(
                Intent(Intent.ACTION_GET_CONTENT).setType("*/*"),
                String("اختر ملفاً للإرفاق"),
            )
            PythonActivity.mActivity.startActivityForResult(
                chooser_intent, PICK_FILE_REQUEST_CODE
            )
        except Exception as exc:
            self.set_main_status(f"{TR('فشل فتح منتقي الملفات')}: {str(exc)[:100]}")

    def copy_picked_uri(self, uri):
        try:
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            OpenableColumns = autoclass("android.provider.OpenableColumns")
            resolver = PythonActivity.mActivity.getContentResolver()

            file_name = None
            file_size = -1
            try:
                cursor = resolver.query(uri, None, None, None, None)
                if cursor is not None and cursor.moveToFirst():
                    name_idx = cursor.getColumnIndex(
                        OpenableColumns.DISPLAY_NAME
                    )
                    if name_idx >= 0:
                        file_name = cursor.getString(name_idx)
                    size_idx = cursor.getColumnIndex(OpenableColumns.SIZE)
                    if size_idx >= 0:
                        file_size = cursor.getLong(size_idx)
                    cursor.close()
            except Exception:
                pass
            if not file_name:
                file_name = f"file_{uuid.uuid4().hex[:6]}"

            local_path = os.path.join(
                self.user_data_dir,
                f"attach_{uuid.uuid4().hex[:6]}_{file_name}"
            )
            stream = resolver.openInputStream(uri)
            with open(local_path, "wb") as out:
                buf = jarray("b")(64 * 1024)
                while True:
                    read_len = stream.read(buf)
                    if read_len <= 0:
                        break
                    out.write(bytes(buf[:read_len]))
            try:
                stream.close()
            except Exception:
                pass

            real_size = os.path.getsize(local_path)
            self.upload_attachment(local_path, file_name, real_size)
        except Exception as exc:
            self.set_main_status(f"{TR('فشل رفع الملف')}:\n{str(exc)[:160]}")

    def upload_attachment(self, local_path, file_name, file_size):
        is_private = self.content_manager.current == "chat"
        if is_private and not self.current_friend:
            return
        self.set_main_status(
            f"{TR('جاري رفع الملف: ')}{file_name} ({format_file_size(file_size)})"
        )
        reply_payload = dict(self.get_reply_payload())
        dt_call(self.clear_reply)
        access_token = self.access_token
        friend_id = (
            self.current_friend["friend_id"] if is_private else None
        )

        def worker():
            try:
                url, service, zipped = upload_file_for_starchat(
                    local_path, access_token=access_token
                )
                payload = {
                    "sender_id": self.user_id,
                    "message_type": "file",
                    "message_text": file_name,
                    "file_name": file_name,
                    "file_size": file_size,
                    "file_url": url,
                    "file_storage": service,
                    "file_zipped": bool(zipped),
                }
                if reply_payload:
                    payload.update(reply_payload)
                if is_private:
                    payload["recipient_id"] = friend_id
                    table = "private_messages"
                else:
                    table = "messages"
                self.api.call("POST", table, {}, payload,
                              "return=representation")
                dt_call(self.set_main_status, TR("تم إرسال الملف بنجاح"))
                if is_private:
                    dt_call(self.refresh_private_messages)
                else:
                    dt_call(self.refresh_group_messages)
            except Exception as exc:
                dt_call(lambda: self.set_main_status(str(exc)[:200]))
            finally:
                try:
                    os.unlink(local_path)
                except Exception:
                    pass

        threading.Thread(target=worker, daemon=True).start()

    def download_file_message(self, msg):
        url = backend_extract_file_url(msg.get("file_url"))
        if not url:
            self.set_main_status(TR("رابط الملف غير موجود."))
            return
        file_name = msg.get("file_name") or "ملف"
        extra_headers = None
        if (msg.get("file_storage") == "supabase") and self.access_token:
            extra_headers = {
                "apikey": SUPABASE_KEY,
                "Authorization": f"Bearer {self.access_token}",
            }
        try:
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            dest_dir = PythonActivity.mActivity.getExternalFilesDir(None)
            dest = os.path.join(
                dest_dir.toString(), "Downloads", file_name
            )
        except Exception:
            dest = os.path.join(self.user_data_dir, file_name)
        self.set_main_status(TR("جاري تنزيل الملف..."))

        def worker():
            try:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                download_file(url, dest, extra_headers=extra_headers)
                dt_call(lambda: self.set_main_status(
                    f"{TR('تم تنزيل الملف إلى:')}\n{dest}"
                ))
            except Exception as exc:
                dt_call(lambda: self.set_main_status(str(exc)[:200]))

        threading.Thread(target=worker, daemon=True).start()

    # ========================================================
    # الرد على رسالة
    # ========================================================

    def get_reply_payload(self):
        if self.reply_target and self.reply_target.get("id"):
            return {
                "reply_to_id": self.reply_target["id"],
                "reply_to_name": self.reply_target["name"],
                "reply_to_body": self.reply_target["body"],
            }
        return {}

    def clear_reply(self, *args):
        self.reply_target = None
        try:
            self.reply_label.text = ""
            self.reply_label.hide = True
            self._cancel_btn.hide = True
        except Exception:
            pass

    def start_reply(self, msg):
        preview = get_message_preview_text(msg)
        name = self.resolve_sender_name(msg)
        self.reply_target = {
            "id": msg.get("id"),
            "name": name,
            "body": preview[:120],
        }
        self.reply_label.text = display_text(
            f"{TR('الرد على ')}{name}: {preview[:60]}"
        )
        self.reply_label.hide = False
        self._cancel_btn.hide = False

    def resolve_sender_name(self, msg):
        if msg.get("sender_id") == self.user_id:
            return TR("أنت")
        if self.current_friend and msg.get("sender_id") == self.current_friend.get("friend_id"):
            return (self.current_friend.get("display_name")
                    or self.current_friend.get("username") or "?")
        return self.get_sender_name(msg.get("sender_id")) or "?"

    def show_message_actions(self, msg, private=False):
        options = []

        options.append((TR("رد على الرسالة"), lambda: self.start_reply(msg)))

        content = msg.get("message_text") or msg.get("body") or ""
        if content:
            options.append((TR("نسخ النص"), lambda: self.copy_text(content)))

        if msg.get("message_type") == "voice":
            options.append((TR("استماع إلى الرسالة الصوتية"),
                            lambda: self.play_voice(msg)))
        if msg.get("message_type") == "file":
            options.append((TR("تنزيل الملف"),
                            lambda: self.download_file_message(msg)))

        if private and msg.get("sender_id") == self.user_id:
            options.append((TR("حذف للجميع"), lambda: self.delete_message(msg, everyone=True)))
        if private:
            options.append((TR("حذف لدي"), lambda: self.delete_message(msg, everyone=False)))

        box = BoxLayout(orientation="vertical", spacing=6, padding=6)
        popup = Popup(title=display_text(TR("الرسائل")),
                      content=box, size_hint=(0.85, 0.6))
        for label, callback in options:
            btn = ui_button(label, size_hint_y=None, height=48)
            btn.bind(on_press=lambda inst, cb=callback: (
                popup.dismiss(),
                Clock.schedule_once(lambda dt: cb(), 0),
            ))
            box.add_widget(btn)
        close = ui_button(TR("إغلاق"), size_hint_y=None, height=48)
        close.bind(on_press=lambda inst: popup.dismiss())
        box.add_widget(close)
        popup.open()

    def copy_text(self, text):
        try:
            from kivy.core.clipboard import Clipboard
            Clipboard.copy(text)
            self.set_main_status(TR("تم النسخ"))
        except Exception:
            pass

    def delete_message(self, msg, everyone=False):
        message_id = msg.get("id")
        if not message_id or not self.current_friend:
            return

        def worker():
            try:
                response = (
                    delete_private_for_everyone(self.api, message_id)
                    if everyone
                    else delete_private_for_me(self.api, message_id)
                )
                if response.status_code not in (200, 204):
                    raise Exception(response.text[:200])
                dt_call(self.refresh_private_messages)
            except Exception as exc:
                dt_call(lambda: self.set_main_status(str(exc)[:200]))

        threading.Thread(target=worker, daemon=True).start()

    # ========================================================
    # الرسائل الصوتية (MediaRecorder بدل ffmpeg+sounddevice)
    # ========================================================

    def request_mic_permission(self, on_granted):
        if not ANDROID:
            dt_call(self.set_main_status, TR("التسجيل متاح على أندرويد فقط"))
            return
        try:
            request_permissions(
                [Permission.RECORD_AUDIO],
                lambda results: dt_call(self.after_mic_permission, list(results), on_granted),
            )
        except Exception:
            Clock.schedule_once(lambda dt: on_granted(), 0)

    def after_mic_permission(self, results, on_granted):
        on_granted()

    def toggle_recording(self, *args):
        if self.recording:
            self.stop_recording()
        else:
            self.request_mic_permission(lambda: Clock.schedule_once(
                lambda dt: self.start_recording(), 0
            ))

    def start_recording(self):
        if self.recording:
            return
        try:
            self.rec_path = os.path.join(
                self.user_data_dir,
                f"voice_{uuid.uuid4().hex[:8]}.m4a"
            )
            MediaRecorder = autoclass("android.media.MediaRecorder")
            recorder = MediaRecorder()
            recorder.setAudioSource(1)          # MIC
            recorder.setOutputFormat(2)         # MPEG_4
            recorder.setAudioEncoder(3)         # AAC
            recorder.setAudioSamplingRate(44100)
            recorder.setAudioEncodingBitRate(96000)
            recorder.setAudioChannels(1)
            recorder.setOutputFile(self.rec_path)
            recorder.prepare()
            recorder.start()
            self.recorder = recorder
            self.recording = True
            self.rec_seconds = 0
            self.mic_button.text = display_text("⏹ إيقاف وإرسال")
            self.rec_timer = Clock.schedule_interval(self.rec_tick, 1)
        except Exception as exc:
            self.set_main_status(f"{TR('تعذر تشغيل الميكروفون:')}\n{str(exc)[:100]}")

    def rec_tick(self, dt):
        self.rec_seconds += 1
        self.set_main_status(
            f"{TR('جاري التسجيل: ')}{self.rec_seconds // 60:02d}:{self.rec_seconds % 60:02d}"
        )

    def stop_recording(self, *args):
        if not self.recording:
            return
        try:
            self.rec_timer.cancel()
        except Exception:
            pass
        self.recording = False
        try:
            self.recorder.stop()
            self.recorder.release()
        except Exception:
            pass
        self.recorder = None
        self.mic_button.text = display_text("🎙 تسجيل")
        duration_ms = self.rec_seconds * 1000
        if self.rec_seconds < 1 or not os.path.exists(self.rec_path):
            self.set_main_status(TR("مدة التسجيل صفر."))
            return
        if not self.api:
            return
        is_private = self.content_manager.current == "chat"
        if is_private and not self.current_friend:
            return
        self.set_main_status(TR("جاري تجهيز الرسالة الصوتية وإرسالها..."))
        reply_payload = dict(self.get_reply_payload())
        dt_call(self.clear_reply)
        path = self.rec_path
        friend_id = self.current_friend["friend_id"] if is_private else None
        storage_path = f"voice/{int(time.time())}_{uuid.uuid4().hex[:8]}.m4a"

        def worker():
            try:
                upload_voice_to_supabase(self.access_token, path, storage_path)
                payload = voice_message_payload(
                    self.user_id, storage_path, "audio/mp4", 44100, 1,
                    duration_ms, recipient_id=friend_id,
                    reply_payload=reply_payload or None,
                )
                table = "private_messages" if is_private else "messages"
                self.api.call("POST", table, {}, payload, "return=representation")
                dt_call(self.set_main_status, TR("تم إرسال الرسالة الصوتية"))
                if is_private:
                    dt_call(self.refresh_private_messages)
                else:
                    dt_call(self.refresh_group_messages)
            except Exception as exc:
                dt_call(lambda: self.set_main_status(str(exc)[:200]))
            finally:
                try:
                    os.unlink(path)
                except Exception:
                    pass

        threading.Thread(target=worker, daemon=True).start()

    def play_voice(self, msg):
        storage_path = msg.get("voice_storage_path")
        if not storage_path:
            self.set_main_status(TR("ملف الرسالة الصوتية غير موجود."))
            return
        url = voice_download_url(storage_path)
        dest = os.path.join(self.user_data_dir, f"play_{uuid.uuid4().hex[:8]}.audio")
        self.set_main_status(TR("جاري تحميل الرسالة الصوتية..."))

        def worker():
            try:
                download_file(
                    url, dest,
                    extra_headers={
                        "apikey": SUPABASE_KEY,
                        "Authorization": f"Bearer {self.access_token}",
                    },
                )
                dt_call(self.start_playing, dest)
            except Exception as exc:
                dt_call(lambda: self.set_main_status(str(exc)[:200]))

        threading.Thread(target=worker, daemon=True).start()

    def start_playing(self, path):
        self.set_main_status(TR("جاري تشغيل الرسالة الصوتية..."))
        try:
            sound = SoundLoader.load(path)
            if sound:
                sound.play()
            self.set_main_status("")
        except Exception as exc:
            self.set_main_status(str(exc)[:200])

    # ========================================================
    # الإعدادات + التحديث التلقائي + الخروج
    # ========================================================

    def build_settings_view(self):
        root = BoxLayout(orientation="vertical", spacing=8, padding=12)

        root.add_widget(ui_label(f"{TR('المستخدم: ')}{self.username or self.display_name}",
                                 bold=True, size_hint_y=None, height=34))

        root.add_widget(ui_label(f"{TR('اللغة')} / Language", size_hint_y=None, height=28))
        self.lang_spinner = Spinner(
            text="العربية" if get_language() == "ar" else "English",
            values=("العربية", "English"),
            size_hint_y=None, height=44,
        )
        self.lang_spinner.bind(text=self.on_language_changed)
        root.add_widget(self.lang_spinner)

        root.add_widget(ui_label(TR("مفتاح API") + " (Pixeldrain)", size_hint_y=None, height=28))
        self.pixeldrain_input = ui_input(multiline=False, size_hint_y=None, height=44)
        self.pixeldrain_input.text = self.store.get("pixeldrain_api_key") or ""
        root.add_widget(self.pixeldrain_input)
        save_key_btn = ui_button(TR("حفظ"), size_hint_y=None, height=44)
        save_key_btn.bind(on_press=self.save_pixeldrain_key)
        root.add_widget(save_key_btn)

        update_btn = ui_button(
            f"{TR('التحقق من التحديثات')} (v{APP_VERSION})",
            size_hint_y=None, height=50
        )
        update_btn.bind(on_press=self.check_updates)
        root.add_widget(update_btn)

        logout_btn = ui_button(TR("تسجيل الخروج"), size_hint_y=None, height=50)
        logout_btn.bind(on_press=self.do_logout)
        root.add_widget(logout_btn)
        return root

    def on_language_changed(self, spinner, text):
        lang = "en" if text == "English" else "ar"
        set_language(lang)
        self.store.set("app_language", lang)

    def save_pixeldrain_key(self, *args):
        key = (self.pixeldrain_input.text or "").strip()
        if key:
            self.store.set("pixeldrain_api_key", key)
        else:
            self.store.delete("pixeldrain_api_key")
        self.set_main_status(TR("تم الحفظ"))

    def auto_check_update(self):
        threading.Thread(target=self._auto_update_worker, daemon=True).start()

    def _auto_update_worker(self):
        try:
            manifest = check_for_update()
        except Exception:
            return
        if manifest:
            dt_call(self.after_check_updates, manifest, automatic=True)

    def evaluate_update_grace(self, manifest):
        """نفس منطق الويندوز: تسجيل أول ظهور للإصدار، وبعد مهلة grace_days
        يصبح التحديث إجبارياً."""
        tracking = self.store.get("update_tracking") or {}
        now_ts = int(time.time())
        if tracking.get("version") != manifest.get("version") or not tracking.get("first_seen"):
            tracking = {"version": manifest.get("version"), "first_seen": now_ts}
            self.store.set("update_tracking", tracking)
        grace_days = int(manifest.get("grace_days") or 3)
        return now_ts - tracking["first_seen"] >= grace_days * 86400

    def check_updates(self, *args):
        self.set_main_status(TR("فحص التحديثات"))

        def worker():
            try:
                manifest = check_for_update()
            except Exception as exc:
                dt_call(lambda: self.set_main_status(
                    f"{TR('تعذر فحص التحديثات:')}\n{str(exc)[:100]}"
                ))
                return
            dt_call(self.after_check_updates, manifest, automatic=False)

        threading.Thread(target=worker, daemon=True).start()

    def after_check_updates(self, manifest, automatic=False):
        if not manifest:
            if not automatic:
                self.set_main_status(TR("أنت تستخدم أحدث إصدار بالفعل (") + APP_VERSION + ")")
            return
        mandatory = self.evaluate_update_grace(manifest)
        new_ver = manifest.get("version", "?")
        box = BoxLayout(orientation="vertical", spacing=8, padding=8)
        popup = Popup(
            title=display_text(
                f"{TR('تحديث إجباري مطلوب - Star Chat (') if mandatory else TR('تحديث جديد متوفر - Star Chat (')}{new_ver})"
            ),
            content=box, size_hint=(0.95, 0.6),
            auto_dismiss=not mandatory,
        )
        notes = ui_label(
            (manifest.get("changelog") or "")[:400]
            + ("" if mandatory else "\n\n"
               + TR("التذكير لاحقاً")),
            size_hint_y=None, height=150
        )
        box.add_widget(notes)
        update_now = ui_button(TR("التحديث الآن"), size_hint_y=None, height=54)
        update_now.bind(on_press=lambda inst: (
            popup.dismiss(),
            self.install_update(manifest),
        ))
        box.add_widget(update_now)
        if not mandatory:
            later = ui_button(TR("التذكير لاحقاً"), size_hint_y=None, height=50)
            later.bind(on_press=lambda inst: popup.dismiss())
            box.add_widget(later)
        else:
            # الإجباري: إذا أُغلقت النافذة ب أي طريقة تعاود الظهور فوراً
            def on_forced_close(*a):
                Clock.schedule_once(lambda dt: self.after_check_updates(
                    manifest, automatic=True), 1
                )
            popup.bind(on_dismiss=on_forced_close)
        popup.open()

    def install_update(self, manifest):
        apk_url = manifest.get("apk_url") or ""
        if not apk_url:
            self.set_main_status(TR("تعذر فحص التحديثات:") + " no apk_url")
            return
        self.set_main_status(TR("جاري تنزيل الإصدار الجديد ") + manifest.get("version", ""))
        if not ANDROID:
            self.set_main_status(TR("التثبيت التلقائي متاح على أندرويد فقط"))
            return

        def worker():
            try:
                self.enqueue_download_and_install(apk_url, manifest)
            except Exception as exc:
                dt_call(lambda: self.set_main_status(str(exc)[:200]))

        threading.Thread(target=worker, daemon=True).start()

    def enqueue_download_and_install(self, apk_url, manifest):
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Context = autoclass("android.content.Context")
        DownloadManager = autoclass("android.app.DownloadManager")
        Request = autoclass("android.app.DownloadManager.Request")
        Environment = autoclass("android.os.Environment")
        Intent = autoclass("android.content.Intent")
        java_uri = autoclass("android.net.Uri")

        context = PythonActivity.mActivity
        dm = context.getSystemService(Context.DOWNLOAD_SERVICE)
        request = Request(java_uri.parse(apk_url))
        request.setTitle("Star Chat Update")
        request.setNotificationVisibility(Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
        request.setDestinationInExternalPublicDir(
            Environment.DIRECTORY_DOWNLOADS, "StarChat-Update.apk"
        )
        request.setMimeType("application/vnd.android.package-archive")
        download_id = dm.enqueue(request)

        deadline = time.time() + 600
        while time.time() < deadline:
            query = autoclass("android.app.DownloadManager.Query")()
            query.setFilterById(download_id)
            cursor = dm.query(query)
            if cursor.moveToFirst():
                status = cursor.getInt(cursor.getColumnIndex("status"))
                if status == DownloadManager.STATUS_SUCCESSFUL:
                    break
                if status == DownloadManager.STATUS_FAILED:
                    raise Exception(TR("فشل تنزيل الملف"))
            cursor.close()
            time.sleep(2)
        else:
            raise Exception(TR("تعذر فحص التحديثات:") + " timeout")

        uri = dm.getUriForDownloadedId(download_id)
        intent = Intent(Intent.ACTION_INSTALL_PACKAGE)
        intent.setData(uri)
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        context.startActivity(intent)
        dt_call(lambda: self.set_main_status(TR("ثبّت التحديث من النافذة الظاهرة")))

    def do_logout(self, *args):
        if self.group_realtime:
            self.group_realtime.stop()
        if self.private_realtime:
            self.private_realtime.stop()
        if self.poll_timer:
            self.poll_timer.cancel()
        self.store.clear_session()
        self.access_token = None
        self.api = None
        self.root_manager.switch_to(self.login_screen)
        self.set_status(TR("تم تسجيل الخروج"))

    def on_stop(self):
        if self.group_realtime:
            self.group_realtime.stop()
        if self.private_realtime:
            self.private_realtime.stop()
        if self.recording:
            try:
                self.recorder.stop()
                self.recorder.release()
            except Exception:
                pass


if __name__ == "__main__":
    Window.softinput_mode = "below_target"
    StarChatApp().run()
