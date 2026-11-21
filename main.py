# -*- coding: utf-8 -*-
"""
Star Chat Android - واجهة بعناصر أندرويد الأصلية (pyjnius)
مبنية خصيصاً لدعم كامل لقارئ الشاشة TalkBack:
- كل الأزرار والحقول عناصر أندرويد حقيقية تنعرف وتتنقل فيها بلمس وسحب
- التنبيهات عبر Toast تقرأ تلقائياً، والإعلانات عبر announceForAccessibility
- اتجاه RTL صحيح والعربية تُعرض بشكل مثالي بدون إعادة تشكيل

الخدمات الخلفية نفسها من نسخة الويندوز (Supabase REST + Realtime + رفع الملفات).
"""

import os
import time
import uuid
import threading

from starchat_backend import (
    APP_VERSION,
    SUPABASE_KEY,
    SettingsStore,
    set_language,
    get_language,
    TR,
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
    extract_file_url as backend_extract_file_url,
    get_message_preview_text,
    format_file_size,
    format_local_time,
    RealtimeClient,
    check_for_update,
)

try:
    from jnius import autoclass, PythonJavaClass, java_method, jarray
    from android.permissions import request_permissions, Permission
    from android import activity as android_activity
    ANDROID = True
except Exception:
    ANDROID = False

PICK_FILE_REQUEST_CODE = 4213
RESULT_OK = -1

J = {}


def load_java():
    """تحميل كل أصناف Java المطلوبة مرة واحدة."""
    J["Activity"] = autoclass("org.kivy.android.PythonActivity")
    J["LinearLayout"] = autoclass("android.widget.LinearLayout")
    J["ScrollView"] = autoclass("android.widget.ScrollView")
    J["TextView"] = autoclass("android.widget.TextView")
    J["Button"] = autoclass("android.widget.Button")
    J["EditText"] = autoclass("android.widget.EditText")
    J["Toast"] = autoclass("android.widget.Toast")
    J["AlertDialogBuilder"] = autoclass("android.app.AlertDialog$Builder")
    J["View"] = autoclass("android.view.View")
    J["Gravity"] = autoclass("android.view.Gravity")
    J["Typeface"] = autoclass("android.graphics.Typeface")
    J["Color"] = autoclass("android.graphics.Color")
    J["Intent"] = autoclass("android.content.Intent")
    J["String"] = autoclass("java.lang.String")
    J["OpenableColumns"] = autoclass("android.provider.OpenableColumns")
    J["MediaRecorder"] = autoclass("android.media.MediaRecorder")
    J["MediaPlayer"] = autoclass("android.media.MediaPlayer")
    J["DownloadManager"] = autoclass("android.app.DownloadManager")
    J["DownloadQuery"] = autoclass("android.app.DownloadManager$Query")
    J["DownloadRequest"] = autoclass("android.app.DownloadManager$Request")
    J["Environment"] = autoclass("android.os.Environment")
    J["Uri"] = autoclass("android.net.Uri")


class PyClickListener(PythonJavaClass):
    """جسر نقرات أندرويد -> بايثون."""

    __javainterfaces__ = ["android/view/View$OnClickListener"]

    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    @java_method("(Landroid/view/View;)V")
    def onClick(self, view):
        try:
            self.callback()
        except Exception:
            pass


class PyDialogClickListener(PythonJavaClass):
    """جسر اختيار عنصر من AlertDialog."""

    __javainterfaces__ = ["android/content/DialogInterface$OnClickListener"]

    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    @java_method("(Landroid/content/DialogInterface;I)V")
    def onClick(self, dialog, which):
        try:
            self.callback(int(which))
        except Exception:
            pass


class PyRunnable(PythonJavaClass):
    """تنفيذ دالة بايثون على خيط الواجهة الرئيسي."""

    __javainterfaces__ = ["java/lang/Runnable"]

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    @java_method("()V")
    def run(self):
        try:
            self.fn()
        except Exception:
            pass


class NativeUI:

    def __init__(self):
        self.activity = J["Activity"].mActivity
        self.files_dir = self.activity.getFilesDir().toString()
        self.store = SettingsStore(self.files_dir)
        set_language(self.store.get("app_language", "ar"))

        self.access_token = self.store.get("access_token")
        self.refresh_token = self.store.get("refresh_token")
        self.user_id = self.store.get("user_id")
        self.username = self.store.get("username") or ""
        self.display_name = self.store.get("display_name") or ""
        self.api = None

        self.content = None
        self.status_view = None
        self.current_tab = "group"
        self.current_friend = None
        self.reply_target = None
        self.drafts = {}
        self.friends_data = []
        self.requests_data = []
        self.group_messages = []
        self.private_messages = []
        self.group_realtime = None
        self.private_realtime = None
        self.recorder = None
        self.recording = False
        self.rec_seconds = 0
        self.rec_path = None
        self.player = None
        self.pixeldrain_input = None
        self.lang_btn = None
        self.keep_alive = threading.Event()

    # ================= أدوات الواجهة =================

    def rtl(self):
        return get_language() == "ar"

    def run_on_ui(self, fn):
        self.activity.runOnUiThread(PyRunnable(fn))

    def announce(self, text):
        try:
            view = self.activity.getWindow().getDecorView()
            view.announceForAccessibility(text)
        except Exception:
            pass

    def toast(self, text):
        try:
            J["Toast"].makeText(
                self.activity, text, J["Toast"].LENGTH_SHORT
            ).show()
            self.announce(text)
        except Exception:
            pass

    def set_status(self, text):
        def _apply():
            if self.status_view:
                self.status_view.setText(text)
            self.announce(text)
        self.run_on_ui(_apply)

    def linear(self, vertical=True):
        layout = J["LinearLayout"](self.activity)
        orientation = (
            J["LinearLayout"].VERTICAL if vertical
            else J["LinearLayout"].HORIZONTAL
        )
        layout.setOrientation(orientation)
        layout.setPadding(dp(8), dp(8), dp(8), dp(8))
        layout.setLayoutDirection(
            1 if self.rtl() else 0
        )
        return layout

    def params(self, width=-1, height=-2, weight=0.0):
        lp = J["LinearLayout"].LayoutParams(width, height, weight)
        lp.setMargins(dp(4), dp(4), dp(4), dp(4))
        return lp

    def text_view(self, text, big=False, bold=False):
        view = J["TextView"](self.activity)
        view.setText(text)
        size = 22 if big else 16
        view.setTextSize(int(size))
        if bold:
            view.setTypeface(None, J["Typeface"].BOLD)
        view.setTextAlignment(5 if self.rtl() else 3)  # textEnd / textStart
        return view

    def button(self, text, on_click, big=False):
        btn = J["Button"](self.activity)
        btn.setText(text)
        btn.setTextSize(int(20 if big else 16))
        btn.setOnClickListener(PyClickListener(
            lambda: thread_safe(on_click)
        ))
        return btn

    def input(self, hint, password=False, multiline=False):
        field = J["EditText"](self.activity)
        field.setHint(hint)
        field.setTextSize(int(16))
        if password:
            field.setInputType(
                129  # TYPE_CLASS_TEXT | TYPE_TEXT_VARIATION_PASSWORD
            )
        elif not multiline:
            field.setInputType(1)  # TYPE_CLASS_TEXT
        if self.rtl():
            field.setTextAlignment(5)
        return field

    def scroll(self, child=None, weight=1.0):
        scroll_view = J["ScrollView"](self.activity)
        scroll_view.setLayoutParams(self.params(-1, -2, weight))
        if child:
            scroll_view.addView(child)
        return scroll_view

    def replace_content(self, builder):
        """إعادة بناء منطقة المحتوى حسب الشاشة الحالية."""
        def _apply():
            self.content.removeAllViews()
            builder(self.content)
        self.run_on_ui(_apply)

    def alert(self, title, items, on_pick, mandatory=False):
        """قائمة حوارية يدعمها TalkBack بالكامل."""
        builder = J["AlertDialogBuilder"](self.activity)
        builder.setTitle(title)
        if items is not None:
            string_items = jarray("java.lang.String")(items)
            builder.setItems(
                string_items,
                PyDialogClickListener(on_pick),
            )
        if not mandatory:
            builder.setNegativeButton(
                TR("إغلاق"), PyDialogClickListener(lambda which: None)
            )
        builder.setCancelable(not mandatory)
        dialog = builder.create()
        dialog.show()
        return dialog


def thread_safe(fn):
    """تنفيذ عمليات الشبكة خارج خيط الواجهة."""
    threading.Thread(target=safe_call, args=(fn,), daemon=True).start()


def safe_call(fn):
    try:
        fn()
    except Exception:
        pass


def dp(value):
    return int(value * 1.0)


class StarChatNative(NativeUI):

    # ================= دورة الحياة =================

    def start(self):
        load_java()
        self.run_on_ui(self.build_root)
        if self.refresh_token:
            threading.Thread(
                target=self.try_restore_session, daemon=True
            ).start()
        threading.Thread(target=self.poll_loop, daemon=True).start()
        # إبقاء خيط بايثون الرئيسي حياً طوال عمر التطبيق
        self.keep_alive.wait()

    def poll_loop(self):
        while True:
            time.sleep(20)
            if not self.api:
                continue
            try:
                if self.current_tab == "group":
                    self.refresh_group_messages()
                elif self.current_tab == "chat" and self.current_friend:
                    self.refresh_private_messages()
            except Exception:
                pass

    def try_restore_session(self):
        try:
            data = refresh_session(self.refresh_token)
        except Exception:
            data = None
        if data and data.get("access_token"):
            self.apply_session(data)
            self.run_on_ui(self.show_main)
            self.toast(TR("مرحباً بعودتك!"))
        else:
            self.run_on_ui(lambda: self.set_status(
                TR("أدخل بيانات الدخول للبدء")
            ))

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

    # ================= البنية الرئيسية =================

    def build_root(self):
        root = self.linear(vertical=True)
        self.status_view = self.text_view("", bold=True)
        self.status_view.setLayoutParams(self.params(-1, -2))
        root.addView(self.status_view, self.params(-1, -2))

        self.content = self.linear(vertical=True)
        self.content.setLayoutParams(self.params(-1, -2, 1.0))
        root.addView(self.content, self.params(-1, -2, 1.0))

        nav = self.linear(vertical=False)
        nav.setLayoutParams(self.params(-1, -2))
        for tab, label in (
            ("group", TR("المحادثات")),
            ("friends", TR("الأصدقاء")),
            ("chat", TR("المحادثة الخاصة")),
            ("settings", TR("الإعدادات")),
        ):
            btn = self.button(label, lambda t=tab: self.switch_tab(t))
            nav.addView(btn, self.params(-2, -2, 1.0))
        root.addView(nav, self.params(-1, -2))

        self.activity.setContentView(root)
        self.build_login()

    def build_login(self):
        self.content.removeAllViews()
        box = self.linear(vertical=True)

        box.addView(self.text_view(
            f"{TR('مرحباً بك في Star Chat (الإصدار ')}{APP_VERSION})",
            big=True, bold=True,
        ), self.params(-1, -2))

        identifier = self.input(TR("اسم المستخدم أو البريد الإلكتروني"))
        password = self.input(TR("كلمة المرور"), password=True)
        self.login_identifier = identifier
        self.login_password = password
        box.addView(identifier, self.params(-1, -2))
        box.addView(password, self.params(-1, -2))

        login_btn = self.button(TR("تسجيل الدخول"), self.on_login, big=True)
        self.login_button = login_btn
        box.addView(login_btn, self.params(-1, -2))

        box.addView(self.text_view("――――――――――"), self.params(-1, -2))

        self.register_open = False
        self.btn_register_toggle = self.button(
            TR("إنشاء حساب جديد"), self.toggle_register
        )
        box.addView(self.btn_register_toggle, self.params(-1, -2))

        self.register_box = self.linear(vertical=True)
        self.reg_username = self.input(TR("اسم المستخدم"))
        self.reg_name = self.input(TR("الاسم الكامل"))
        self.reg_email = self.input(TR("البريد الإلكتروني"))
        self.reg_password = self.input(TR("كلمة المرور"), password=True)
        self.reg_confirm = self.input(TR("تأكيد كلمة المرور"), password=True)
        reg_submit = self.button(TR("إنشاء الحساب"), self.on_register, big=True)
        for widget in (
            self.reg_username, self.reg_name, self.reg_email,
            self.reg_password, self.reg_confirm,
        ):
            self.register_box.addView(widget, self.params(-1, -2))
        self.register_box.addView(reg_submit, self.params(-1, -2))

        scroll = self.scroll(box)
        self.content.addView(scroll, self.params(-1, -2, 1.0))
        self.set_status(TR("أدخل بيانات الدخول للبدء"))

    def toggle_register(self):
        self.register_open = not self.register_open

        def _apply():
            if self.register_open:
                self.content.addView(self.register_box)
                self.btn_register_toggle.setText(TR("إخفاء التسجيل"))
            else:
                self.content.removeView(self.register_box)
                self.btn_register_toggle.setText(TR("إنشاء حساب جديد"))
        self.run_on_ui(_apply)

    def on_login(self):
        identifier = (self.login_identifier.getText().toString() or "").strip()
        password = self.login_password.getText().toString() or ""
        if not identifier or not password:
            self.set_status(TR("يرجى إدخال اسم المستخدم أو البريد الإلكتروني وكلمة المرور."))
            return
        self.set_status(TR("جاري تسجيل الدخول..."))

        def work():
            try:
                data = backend_login(identifier, password)
            except Exception as exc:
                self.run_on_ui(lambda: self.set_status(str(exc)[:160]))
                return
            self.apply_session(data)
            self.run_on_ui(self.show_main)
        threading.Thread(target=work, daemon=True).start()

    def on_register(self):
        username = (self.reg_username.getText().toString() or "").strip()
        name = (self.reg_name.getText().toString() or "").strip()
        email = (self.reg_email.getText().toString() or "").strip()
        password = self.reg_password.getText().toString() or ""
        confirm = self.reg_confirm.getText().toString() or ""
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
        self.set_status(TR("جاري إنشاء الحساب..."))

        def work():
            try:
                backend_signup(email, password, username, name)
                data = backend_login(username, password)
            except Exception as exc:
                self.run_on_ui(lambda: self.set_status(str(exc)[:160]))
                return
            self.apply_session(data)
            self.run_on_ui(self.show_main)
        threading.Thread(target=work, daemon=True).start()

    # ================= الشاشة الرئيسية =================

    def show_main(self):
        self.run_on_ui(lambda: self.switch_tab("group"))
        self.refresh_group_messages()
        self.start_group_realtime()
        self.auto_check_update()

    def switch_tab(self, tab):
        self.current_tab = tab
        if tab == "friends":
            self.replace_content(self.build_friends)
            self.refresh_friends()
        elif tab == "chat":
            self.replace_content(self.build_chat)
            self.refresh_private_messages()
        elif tab == "settings":
            self.replace_content(self.build_settings)
        else:
            self.current_tab = "group"
            self.replace_content(self.build_group)
            self.refresh_group_messages()

    # ================= المحادثة الجماعية =================

    def build_group(self, container):
        self.group_list_holder = self.linear(vertical=True)
        scroll = self.scroll(self.group_list_holder)
        container.addView(scroll, self.params(-1, -2, 1.0))
        container.addView(self.build_reply_bar())
        container.addView(self.build_input_row(private=False))
        self.render_group_messages()

    def build_reply_bar(self):
        bar = self.linear(vertical=False)
        bar.setLayoutParams(self.params(-1, -2))
        self.reply_view = self.text_view("")
        bar.addView(self.reply_view, self.params(-1, -2, 1.0))
        cancel = self.button(TR("إلغاء الرد"), self.clear_reply)
        self.reply_cancel_view = cancel
        bar.addView(cancel, self.params(-2, -2))
        self.update_reply_bar()
        return bar

    def update_reply_bar(self):
        def _apply():
            if not self.reply_view:
                return
            if self.reply_target:
                self.reply_view.setText(
                    f"{TR('الرد على ')}{self.reply_target['name']}: "
                    f"{self.reply_target['body'][:60]}"
                )
                self.reply_cancel_view.setVisibility(J["View"].VISIBLE)
            else:
                self.reply_view.setText("")
                self.reply_cancel_view.setVisibility(J["View"].GONE)
        self.run_on_ui(_apply)

    def build_input_row(self, private=False):
        row = self.linear(vertical=False)
        row.setLayoutParams(self.params(-1, -2))
        if private:
            field = self.input(TR("اكتب رسالة واضغط الإرسال"))
            self.private_input = field
        else:
            field = self.input(TR("اكتب رسالة واضغط الإرسال"))
            self.group_input = field
        row.addView(field, self.params(-1, -2, 1.0))
        send = self.button(TR("إرسال"), lambda: self.send_message(private))
        row.addView(send, self.params(-2, -2))
        attach = self.button("📎", lambda: self.on_attach_file(private))
        row.addView(attach, self.params(-2, -2))
        mic = self.button("🎙", self.toggle_recording)
        self.mic_button = mic
        row.addView(mic, self.params(-2, -2))
        return row

    def refresh_group_messages(self, *args):
        if not self.api:
            return

        def work():
            try:
                rows = fetch_group_messages(self.api)
                self.group_messages = rows or []
                self.run_on_ui(self.render_group_messages)
            except Exception as exc:
                self.run_on_ui(lambda: self.toast(str(exc)[:120]))

        threading.Thread(target=work, daemon=True).start()

    def get_sender_name(self, sender_id):
        try:
            rows = self.api.call("GET", "profiles", {
                "select": "id,username,display_name",
                "id": f"eq.{sender_id}",
            })
            if rows:
                return (rows[0].get("display_name")
                        or rows[0].get("username"))
        except Exception:
            pass
        return "؟"

    def render_group_messages(self):
        if not self.group_list_holder:
            return
        keep_draft = ""
        if getattr(self, "group_input", None):
            try:
                keep_draft = self.group_input.getText().toString()
            except Exception:
                pass
        self.group_list_holder.removeAllViews()
        for msg in self.group_messages:
            sender = (
                TR("أنت")
                if msg.get("sender_id") == self.user_id
                else self.get_sender_name(msg.get("sender_id"))
            )
            text = self.format_message_text(msg, sender)
            row = self.button(text, lambda m=msg: self.show_message_actions(
                m, private=False
            ))
            self.group_list_holder.addView(row, self.params(-1, -2))
        if getattr(self, "group_input", None):
            try:
                self.group_input.setText(keep_draft)
            except Exception:
                pass

    def send_message(self, private):
        if private:
            field = getattr(self, "private_input", None)
        else:
            field = getattr(self, "group_input", None)
        if not field:
            return
        text = (field.getText().toString() or "").strip()
        if not text or not self.api:
            return
        if private and not self.current_friend:
            self.toast(TR("اختر صديقاً أولاً."))
            return
        field.setText("")
        reply_payload = self.get_reply_payload()
        self.clear_reply()
        friend_id = self.current_friend["friend_id"] if private else None

        def work():
            try:
                if private:
                    send_private_text(self.api, self.user_id, friend_id,
                                      text, reply_payload or None)
                    self.refresh_private_messages()
                else:
                    send_group_text(self.api, self.user_id, text,
                                    reply_payload or None)
                    self.refresh_group_messages()
                self.toast(TR("تم الإرسال"))
            except Exception as exc:
                self.run_on_ui(lambda: self.toast(str(exc)[:160]))

        thread_safe(work)

    def start_group_realtime(self):
        if self.group_realtime:
            self.group_realtime.stop()
        self.group_realtime = RealtimeClient(
            self.access_token,
            "realtime:public:messages",
            "messages",
            on_change=lambda m: self.on_incoming(
                self.group_messages, self.refresh_group_messages
            ),
        )
        self.group_realtime.start()

    def on_incoming(self, container, refresh):
        old_count = len(container)
        refresh()
        self.announce(TR("رسالة جديدة"))

    # ================= الأصدقاء =================

    def build_friends(self, container):
        self.friends_holder = self.linear(vertical=True)
        scroll_friends = self.scroll(self.friends_holder, weight=0.45)
        container.addView(self.text_view(TR("الأصدقاء المقبولون"), bold=True),
                          self.params(-1, -2))
        container.addView(scroll_friends, self.params(-1, -2, 0.45))

        self.requests_holder = self.linear(vertical=True)
        scroll_requests = self.scroll(self.requests_holder, weight=0.25)
        container.addView(self.text_view(TR("طلبات الصداقة الواردة"), bold=True),
                          self.params(-1, -2))
        container.addView(scroll_requests, self.params(-1, -2, 0.25))

        container.addView(self.text_view(TR("البحث عن أشخاص"), bold=True),
                          self.params(-1, -2))
        self.search_term = self.input(TR("اكتب الاسم أو اسم المستخدم"))
        container.addView(self.search_term, self.params(-1, -2))
        search_btn = self.button(TR("بحث"), self.on_search)
        container.addView(search_btn, self.params(-1, -2))

        self.search_holder = self.linear(vertical=True)
        scroll_search = self.scroll(self.search_holder, weight=0.3)
        container.addView(scroll_search, self.params(-1, -2, 0.3))

        self.render_friends()

    def refresh_friends(self, *args):
        if not self.api:
            return

        def work():
            try:
                friends, requests = load_friends_and_requests(
                    self.api, self.user_id
                )
                self.friends_data = friends
                self.requests_data = requests
                self.run_on_ui(self.render_friends)
            except Exception as exc:
                self.run_on_ui(lambda: self.toast(str(exc)[:120]))

        threading.Thread(target=work, daemon=True).start()

    def render_friends(self):
        if not getattr(self, "friends_holder", None):
            return
        self.friends_holder.removeAllViews()
        for friend in self.friends_data:
            name = (friend.get("display_name")
                    or friend.get("username"))
            btn = self.button(
                f"👤 {name}",
                lambda f=friend: self.open_private_chat(f),
            )
            self.friends_holder.addView(btn, self.params(-1, -2))
        if not self.friends_data:
            self.friends_holder.addView(self.text_view(
                TR("ليس لديك أصدقاء حالياً.")
            ), self.params(-1, -2))

        self.requests_holder.removeAllViews()
        for req in self.requests_data:
            name = (req.get("display_name")
                    or req.get("username"))
            btn = self.button(
                f"🔔 {name} - {TR('قبول')}",
                lambda r=req, a=True: self.answer_request(r, "accepted"),
            )
            self.requests_holder.addView(btn, self.params(-1, -2))
            reject = self.button(
                f"✖ {name} - {TR('رفض')}",
                lambda r=req: self.answer_request(r, "rejected"),
            )
            self.requests_holder.addView(reject, self.params(-1, -2))
        if not self.requests_data:
            self.requests_holder.addView(self.text_view(
                TR("لا توجد طلبات صداقة واردة حالياً.")
            ), self.params(-1, -2))

    def on_search(self):
        term = (self.search_term.getText().toString() or "").strip()
        if len(term) < 2 or not self.api:
            self.toast(TR("اكتب حرفين على الأقل للبحث."))
            return

        def work():
            try:
                rows = search_users(self.api, self.user_id, term)
                self.search_data = rows or []
                self.run_on_ui(self.render_search)
            except Exception as exc:
                self.run_on_ui(lambda: self.toast(str(exc)[:120]))

        threading.Thread(target=work, daemon=True).start()

    def render_search(self):
        self.search_holder.removeAllViews()
        for user in getattr(self, "search_data", []):
            name = (user.get("display_name") or user.get("username"))
            uname = user.get("username") or ""
            btn = self.button(
                f"👤 {name} ({uname}) - {TR('طلب صداقة')}",
                lambda u=user: self.add_friend(u),
            )
            self.search_holder.addView(btn, self.params(-1, -2))
        if not getattr(self, "search_data", []):
            self.search_holder.addView(self.text_view(
                TR("لا يوجد مستخدمون بهذا الاسم.")
            ), self.params(-1, -2))

    def add_friend(self, user):
        def work():
            try:
                send_friend_request(self.api, self.user_id, user["id"])
                self.toast(TR("تم إرسال طلب الصداقة."))
                self.refresh_friends()
            except Exception as exc:
                self.run_on_ui(lambda: self.toast(str(exc)[:160]))

        thread_safe(work)

    def answer_request(self, req, status):
        def work():
            try:
                answer_friend_request(self.api, req["id"], status)
                self.toast(TR("تم قبول طلب الصداقة.")
                           if status == "accepted" else TR("تم رفض الطلب"))
                self.refresh_friends()
            except Exception as exc:
                self.run_on_ui(lambda: self.toast(str(exc)[:160]))

        thread_safe(work)

    # ================= المحادثة الخاصة =================

    def build_chat(self, container):
        title = self.current_friend and (
            self.current_friend.get("display_name")
            or self.current_friend.get("username")
        ) or TR("اختر صديقاً أولاً.")
        container.addView(self.text_view(
            f"{TR('محادثة خاصة مع ')}{title}", bold=True
        ), self.params(-1, -2))
        self.chat_list_holder = self.linear(vertical=True)
        scroll = self.scroll(self.chat_list_holder)
        container.addView(scroll, self.params(-1, -2, 1.0))
        container.addView(self.build_reply_bar())
        container.addView(self.build_input_row(private=True))
        self.render_private_messages()

    def open_private_chat(self, friend):
        if self.private_realtime:
            self.private_realtime.stop()
            self.private_realtime = None
        self.current_friend = friend
        self.reply_target = None
        self.current_tab = "chat"
        self.replace_content(self.build_chat)
        self.refresh_private_messages()
        self.private_realtime = RealtimeClient(
            self.access_token,
            f"realtime:public:private_messages:{self.user_id}",
            "private_messages",
            server_filter=f"recipient_id.eq.{self.user_id}",
            on_change=lambda m: self.on_incoming(
                self.private_messages, self.refresh_private_messages
            ),
        )
        self.private_realtime.start()
        self.toast(TR("محادثة خاصة مع ") + (
            friend.get("display_name") or friend.get("username")
        ))

    def refresh_private_messages(self, *args):
        if not self.api or not self.current_friend:
            return
        friend_id = self.current_friend["friend_id"]

        def work():
            try:
                rows = fetch_private_messages(
                    self.api, self.user_id, friend_id
                )
                self.private_messages = rows or []
                self.run_on_ui(self.render_private_messages)
            except Exception as exc:
                self.run_on_ui(lambda: self.toast(str(exc)[:120]))

        threading.Thread(target=work, daemon=True).start()

    def render_private_messages(self):
        if not getattr(self, "chat_list_holder", None):
            return
        keep_draft = ""
        if getattr(self, "private_input", None):
            try:
                keep_draft = self.private_input.getText().toString()
            except Exception:
                pass
        self.chat_list_holder.removeAllViews()
        for msg in self.private_messages:
            sender = (
                TR("أنت")
                if msg.get("sender_id") == self.user_id
                else (
                    self.current_friend.get("display_name")
                    or self.current_friend.get("username") or "؟"
                )
            )
            text = self.format_message_text(msg, sender)
            row = self.button(text, lambda m=msg: self.show_message_actions(
                m, private=True
            ))
            self.chat_list_holder.addView(row, self.params(-1, -2))
        if getattr(self, "private_input", None):
            try:
                self.private_input.setText(keep_draft)
            except Exception:
                pass

    # ================= عرض/إجراءات الرسائل =================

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
            file_name = (msg.get("file_name")
                         or msg.get("message_text") or TR("ملف"))
            content = f"📎 {file_name}"
        else:
            content = (msg.get("message_text")
                       or msg.get("body") or "")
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

    def resolve_sender_name(self, msg):
        if msg.get("sender_id") == self.user_id:
            return TR("أنت")
        if self.current_friend and msg.get("sender_id") == self.current_friend.get("friend_id"):
            return (self.current_friend.get("display_name")
                    or self.current_friend.get("username") or "؟")
        return self.get_sender_name(msg.get("sender_id")) or "؟"

    def get_reply_payload(self):
        if self.reply_target and self.reply_target.get("id"):
            return {
                "reply_to_id": self.reply_target["id"],
                "reply_to_name": self.reply_target["name"],
                "reply_to_body": self.reply_target["body"],
            }
        return {}

    def clear_reply(self):
        self.reply_target = None
        self.update_reply_bar()

    def show_message_actions(self, msg, private=False):
        options = []
        callbacks = []

        def add(label, fn):
            options.append(label)
            callbacks.append(fn)

        add(TR("رد على الرسالة"), lambda: self.start_reply(msg))
        if msg.get("reply_to_id"):
            add(TR("الانتقال إلى الرسالة الأصلية"),
                lambda: self.jump_to_original(msg))
        content = msg.get("message_text") or msg.get("body") or ""
        if content:
            add(TR("نسخ النص"), lambda: self.copy_text(content))
        if msg.get("message_type") == "voice":
            add(TR("استماع إلى الرسالة الصوتية"),
                lambda: self.play_voice(msg))
        if msg.get("message_type") == "file":
            add(TR("تنزيل الملف"), lambda: self.download_file_message(msg))
        if private:
            add(TR("حذف لدي"), lambda: self.delete_message(msg, everyone=False))
            if msg.get("sender_id") == self.user_id:
                add(TR("حذف للجميع"),
                    lambda: self.delete_message(msg, everyone=True))

        def on_pick(index):
            if 0 <= index < len(callbacks):
                thread_safe(callbacks[index])

        self.alert(TR("الرسائل"), options, on_pick)

    def start_reply(self, msg):
        preview = get_message_preview_text(msg)
        self.reply_target = {
            "id": msg.get("id"),
            "name": self.resolve_sender_name(msg),
            "body": preview[:120],
        }
        self.update_reply_bar()
        self.toast(TR("الرد على ") + self.reply_target["name"])

    def jump_to_original(self, msg):
        """الانتقال للرسالة الأصلية: البحث عنها بالقائمة الحالية والإعلان عنها."""
        reply_id = msg.get("reply_to_id")
        if not reply_id:
            return
        current = (
            self.private_messages
            if self.current_tab == "chat"
            else self.group_messages
        )
        original = next(
            (m for m in current if m.get("id") == reply_id), None
        )
        if original is None:
            self.toast(TR("رابط الملف غير موجود."))
            return
        sender = self.resolve_sender_name(original)
        text = self.format_message_text(original, sender)
        self.announce(text)

    def copy_text(self, text):
        try:
            ClipboardManager = autoclass(
                "android.content.ClipboardManager"
            )
            ClipData = autoclass("android.content.ClipData")
            manager = self.activity.getSystemService(
                self.activity.CLIPBOARD_SERVICE
            )
            manager.setPrimaryClip(
                ClipData.newPlainText("text", text)
            )
            self.toast(TR("تم النسخ"))
        except Exception:
            pass

    def delete_message(self, msg, everyone=False):
        message_id = msg.get("id")
        if not message_id or not self.current_friend:
            return

        def work():
            try:
                response = (
                    delete_private_for_everyone(self.api, message_id)
                    if everyone
                    else delete_private_for_me(self.api, message_id)
                )
                if response.status_code not in (200, 204):
                    raise Exception(response.text[:160])
                self.toast(TR("تم الحذف"))
                self.refresh_private_messages()
            except Exception as exc:
                self.run_on_ui(lambda: self.toast(str(exc)[:160]))

        thread_safe(work)

    # ================= الرسائل الصوتية =================

    def toggle_recording(self):
        if self.recording:
            self.stop_recording()
        else:
            try:
                request_permissions(
                    [Permission.RECORD_AUDIO],
                    lambda results: thread_safe(self.start_recording),
                )
            except Exception:
                self.start_recording()

    def start_recording(self):
        if self.recording:
            return
        try:
            path = os.path.join(
                self.files_dir, f"voice_{uuid.uuid4().hex[:8]}.m4a"
            )
            recorder = J["MediaRecorder"]()
            recorder.setAudioSource(1)
            recorder.setOutputFormat(2)
            recorder.setAudioEncoder(3)
            recorder.setAudioSamplingRate(44100)
            recorder.setAudioEncodingBitRate(96000)
            recorder.setAudioChannels(1)
            recorder.setOutputFile(path)
            recorder.prepare()
            recorder.start()
            self.recorder = recorder
            self.rec_path = path
            self.recording = True
            self.rec_seconds = 0
            self.toast(TR("جاري التسجيل: ") + "00:00")

            def tick():
                while self.recording:
                    time.sleep(1)
                    self.rec_seconds += 1
                    self.announce(
                        f"{TR('جاري التسجيل: ')}"
                        f"{self.rec_seconds // 60:02d}:{self.rec_seconds % 60:02d}"
                    )

            self.rec_tick_thread = threading.Thread(target=tick, daemon=True)
            self.rec_tick_thread.start()
        except Exception as exc:
            self.run_on_ui(lambda: self.toast(
                f"{TR('تعذر تشغيل الميكروفون:')} {str(exc)[:100]}"
            ))

    def stop_recording(self):
        if not self.recording:
            return
        self.recording = False
        try:
            self.recorder.stop()
            self.recorder.release()
        except Exception:
            pass
        self.recorder = None
        if self.rec_seconds < 1 or not os.path.exists(self.rec_path):
            self.toast(TR("مدة التسجيل صفر."))
            return
        if not self.api:
            return
        is_private = self.current_tab == "chat" and self.current_friend
        reply_payload = self.get_reply_payload()
        self.clear_reply()
        path = self.rec_path
        friend_id = self.current_friend["friend_id"] if is_private else None
        storage_path = f"voice/{int(time.time())}_{uuid.uuid4().hex[:8]}.m4a"
        self.toast(TR("جاري تجهيز الرسالة الصوتية وإرسالها..."))

        def work():
            try:
                upload_voice_to_supabase(self.access_token, path, storage_path)
                payload = voice_message_payload(
                    self.user_id, storage_path, "audio/mp4", 44100, 1,
                    self.rec_seconds * 1000,
                    recipient_id=friend_id,
                    reply_payload=reply_payload or None,
                )
                table = "private_messages" if is_private else "messages"
                self.api.call("POST", table, {}, payload,
                              "return=representation")
                self.toast(TR("تم إرسال الرسالة الصوتية"))
                if is_private:
                    self.refresh_private_messages()
                else:
                    self.refresh_group_messages()
            except Exception as exc:
                self.run_on_ui(lambda: self.toast(str(exc)[:160]))
            finally:
                try:
                    os.unlink(path)
                except Exception:
                    pass

        thread_safe(work)

    def play_voice(self, msg):
        storage_path = msg.get("voice_storage_path")
        if not storage_path:
            self.toast(TR("ملف الرسالة الصوتية غير موجود."))
            return
        url = voice_download_url(storage_path)
        dest = os.path.join(self.files_dir, f"play_{uuid.uuid4().hex[:8]}.audio")
        self.toast(TR("جاري تحميل الرسالة الصوتية..."))

        def work():
            try:
                download_file(url, dest, extra_headers={
                    "apikey": SUPABASE_KEY,
                    "Authorization": f"Bearer {self.access_token}",
                })
                self.run_on_ui(lambda: self.start_playing(dest))
            except Exception as exc:
                self.run_on_ui(lambda: self.toast(str(exc)[:160]))

        thread_safe(work)

    def start_playing(self, path):
        try:
            if self.player:
                try:
                    self.player.release()
                except Exception:
                    pass
            player = J["MediaPlayer"]()
            player.setDataSource(path)
            player.prepare()
            player.start()
            self.player = player
            self.toast(TR("جاري تشغيل الرسالة الصوتية..."))
        except Exception as exc:
            self.toast(str(exc)[:160])

    # ================= إرفاق الملفات =================

    def on_attach_file(self, private=False):
        if not self.api:
            self.toast(TR("الإرفاق متاح بعد تسجيل الدخول"))
            return
        self.attach_private = private
        try:
            Intent = J["Intent"]
            chooser = Intent.createChooser(
                Intent(Intent.ACTION_GET_CONTENT).setType("*/*"),
                J["String"]("اختر ملفاً للإرفاق"),
            )
            self.activity.startActivityForResult(
                chooser, PICK_FILE_REQUEST_CODE
            )
        except Exception as exc:
            self.toast(f"{TR('فشل فتح منتقي الملفات')}: {str(exc)[:100]}")

    def handle_picked_uri(self, uri):
        try:
            resolver = self.activity.getContentResolver()
            file_name = None
            try:
                cursor = resolver.query(uri, None, None, None, None)
                if cursor is not None and cursor.moveToFirst():
                    name_idx = cursor.getColumnIndex(
                        J["OpenableColumns"].DISPLAY_NAME
                    )
                    if name_idx >= 0:
                        file_name = cursor.getString(name_idx)
                    cursor.close()
            except Exception:
                pass
            if not file_name:
                file_name = f"file_{uuid.uuid4().hex[:6]}"

            local_path = os.path.join(
                self.files_dir, f"attach_{uuid.uuid4().hex[:6]}_{file_name}"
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
            self.upload_attachment(local_path, file_name,
                                   os.path.getsize(local_path))
        except Exception as exc:
            self.run_on_ui(lambda: self.toast(
                f"{TR('فشل رفع الملف')}: {str(exc)[:160]}"
            ))

    def upload_attachment(self, local_path, file_name, file_size):
        is_private = self.attach_private and self.current_friend
        if self.attach_private and not self.current_friend:
            self.toast(TR("اختر صديقاً أولاً."))
            return
        self.toast(f"{TR('جاري رفع الملف: ')}{file_name}")
        reply_payload = self.get_reply_payload()
        self.clear_reply()
        access_token = self.access_token
        friend_id = self.current_friend["friend_id"] if is_private else None

        def work():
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
                self.toast(TR("تم إرسال الملف بنجاح"))
                if is_private:
                    self.refresh_private_messages()
                else:
                    self.refresh_group_messages()
            except Exception as exc:
                self.run_on_ui(lambda: self.toast(str(exc)[:160]))
            finally:
                try:
                    os.unlink(local_path)
                except Exception:
                    pass

        thread_safe(work)

    def download_file_message(self, msg):
        url = backend_extract_file_url(msg.get("file_url"))
        if not url:
            self.toast(TR("رابط الملف غير موجود."))
            return
        file_name = msg.get("file_name") or "ملف"
        extra_headers = None
        if (msg.get("file_storage") == "supabase") and self.access_token:
            extra_headers = {
                "apikey": SUPABASE_KEY,
                "Authorization": f"Bearer {self.access_token}",
            }
        dest = os.path.join(self.files_dir, "Downloads", file_name)
        self.toast(TR("جاري تنزيل الملف..."))

        def work():
            try:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                download_file(url, dest, extra_headers=extra_headers)
                self.toast(f"{TR('تم تنزيل الملف إلى:')} {dest}")
            except Exception as exc:
                self.run_on_ui(lambda: self.toast(str(exc)[:160]))

        thread_safe(work)

    # ================= الإعدادات + التحديثات =================

    def build_settings(self, container):
        container.addView(self.text_view(
            f"{TR('المستخدم: ')}{self.username or self.display_name}",
            big=True, bold=True,
        ), self.params(-1, -2))

        self.lang_btn = self.button(
            f"{TR('اللغة')}: "
            + ("العربية" if get_language() == "ar" else "English"),
            self.toggle_language,
        )
        container.addView(self.lang_btn, self.params(-1, -2))

        container.addView(self.text_view("Pixeldrain - " + TR("مفتاح API")),
                          self.params(-1, -2))
        self.pixeldrain_input = self.input(TR("مفتاح API"))
        self.pixeldrain_input.setText(
            self.store.get("pixeldrain_api_key") or ""
        )
        container.addView(self.pixeldrain_input, self.params(-1, -2))
        save_key = self.button(TR("حفظ"), self.save_pixeldrain_key)
        container.addView(save_key, self.params(-1, -2))

        update_btn = self.button(
            f"{TR('التحقق من التحديثات')} (v{APP_VERSION})",
            self.manual_check_update, big=True,
        )
        container.addView(update_btn, self.params(-1, -2))

        logout_btn = self.button(TR("تسجيل الخروج"), self.do_logout, big=True)
        container.addView(logout_btn, self.params(-1, -2))

    def toggle_language(self):
        new_lang = "en" if get_language() == "ar" else "ar"
        set_language(new_lang)
        self.store.set("app_language", new_lang)
        self.toast(TR("تم حفظ اللغة"))
        self.replace_content(self.build_settings)

    def save_pixeldrain_key(self):
        key = (self.pixeldrain_input.getText().toString() or "").strip()
        if key:
            self.store.set("pixeldrain_api_key", key)
        else:
            self.store.delete("pixeldrain_api_key")
        self.toast(TR("تم الحفظ"))

    def manual_check_update(self):
        self.toast(TR("فحص التحديثات"))
        self.check_and_show_update(automatic=False)

    def auto_check_update(self):
        self.check_and_show_update(automatic=True)

    def check_and_show_update(self, automatic=True):
        def work():
            try:
                manifest = check_for_update()
            except Exception:
                return
            if manifest:
                self.run_on_ui(lambda: self.show_update_dialog(manifest))
            elif not automatic:
                self.toast(TR("أنت تستخدم أحدث إصدار بالفعل (") + APP_VERSION + ")")

        threading.Thread(target=work, daemon=True).start()

    def evaluate_update_grace(self, manifest):
        tracking = self.store.get("update_tracking") or {}
        now_ts = int(time.time())
        if tracking.get("version") != manifest.get("version") or not tracking.get("first_seen"):
            tracking = {
                "version": manifest.get("version"),
                "first_seen": now_ts,
            }
            self.store.set("update_tracking", tracking)
        grace_days = int(manifest.get("grace_days") or 3)
        return now_ts - tracking["first_seen"] >= grace_days * 86400

    def show_update_dialog(self, manifest):
        mandatory = self.evaluate_update_grace(manifest)
        new_ver = manifest.get("version", "؟")
        title = (
            f"{TR('تحديث إجباري مطلوب - Star Chat (') if mandatory else TR('تحديث جديد متوفر - Star Chat (')}{new_ver})"
        )
        builder = J["AlertDialogBuilder"](self.activity)
        builder.setTitle(title)
        builder.setMessage(manifest.get("changelog") or "")
        builder.setCancelable(not mandatory)
        builder.setPositiveButton(
            TR("التحديث الآن"),
            PyDialogClickListener(lambda which: self.install_update(manifest)),
        )
        if not mandatory:
            builder.setNegativeButton(
                TR("التذكير لاحقاً"),
                PyDialogClickListener(lambda which: None),
            )
        dialog = builder.create()
        if mandatory:
            dialog.setOnDismissListener(self.forced_dismiss_listener(manifest))
        dialog.show()

    def forced_dismiss_listener(self, manifest):
        class Listener(PythonJavaClass):
            __javainterfaces__ = ["android/content/DialogInterface$OnDismissListener"]

            def __init__(self, outer):
                super().__init__()
                self.outer = outer

            @java_method("(Landroid/content/DialogInterface;)V")
            def onDismiss(self, dialog):
                time.sleep(1)
                self.outer.run_on_ui(
                    lambda: self.outer.show_update_dialog(manifest)
                )
        return Listener(self)

    def install_update(self, manifest):
        apk_url = manifest.get("apk_url") or ""
        if not apk_url:
            self.toast(TR("تعذر فحص التحديثات:") + " no apk_url")
            return
        self.toast(TR("جاري تنزيل الإصدار الجديد ") + manifest.get("version", ""))

        def work():
            try:
                context = self.activity
                dm = context.getSystemService(
                    context.DOWNLOAD_SERVICE
                )
                request = J["DownloadRequest"](J["Uri"].parse(apk_url))
                request.setTitle("Star Chat Update")
                request.setNotificationVisibility(3)  # VISIBILITY_VISIBLE_NOTIFY_COMPLETED
                request.setDestinationInExternalPublicDir(
                    J["Environment"].DIRECTORY_DOWNLOADS,
                    "StarChat-Update.apk",
                )
                request.setMimeType(
                    "application/vnd.android.package-archive"
                )
                download_id = dm.enqueue(request)

                deadline = time.time() + 600
                done = False
                while time.time() < deadline:
                    query = J["DownloadQuery"]()
                    query.setFilterById(download_id)
                    cursor = dm.query(query)
                    if cursor.moveToFirst():
                        status = cursor.getInt(
                            cursor.getColumnIndex("status")
                        )
                        if status == 8:  # STATUS_SUCCESSFUL
                            done = True
                            cursor.close()
                            break
                        if status == 16:  # STATUS_FAILED
                            cursor.close()
                            raise Exception(TR("فشل تنزيل الملف"))
                    cursor.close()
                    time.sleep(2)
                if not done:
                    raise Exception(TR("فشل تنزيل الملف"))

                uri = dm.getUriForDownloadedId(download_id)
                intent = J["Intent"](Intent_ACTION_INSTALL_PACKAGE)
                intent.setData(uri)
                intent.addFlags(1)  # FLAG_GRANT_READ_URI_PERMISSION
                intent.addFlags(0x10000000)  # FLAG_ACTIVITY_NEW_TASK
                context.startActivity(intent)
                self.toast(TR("ثبّت التحديث من النافذة الظاهرة"))
            except Exception as exc:
                self.run_on_ui(lambda: self.toast(str(exc)[:160]))

        thread_safe(work)

    def do_logout(self):
        if self.group_realtime:
            self.group_realtime.stop()
        if self.private_realtime:
            self.private_realtime.stop()
        self.store.clear_session()
        self.api = None
        self.access_token = None
        self.run_on_ui(self.build_login)
        self.toast(TR("تم تسجيل الخروج"))


Intent_ACTION_INSTALL_PACKAGE = "android.intent.action.INSTALL_PACKAGE"


def safe_call(fn):
    try:
        fn()
    except Exception:
        pass


def thread_safe(fn):
    threading.Thread(target=safe_call, args=(fn,), daemon=True).start()


if __name__ == "__main__":
    if ANDROID:
        load_java()
        app = StarChatNative()
        # ربط نتيجة منتقي الملفات
        def on_activity_result(request_code, result_code, intent):
            if request_code != PICK_FILE_REQUEST_CODE:
                return
            if result_code != RESULT_OK or intent is None:
                return
            try:
                uri = intent.getData()
            except Exception:
                uri = None
            if uri is not None:
                thread_safe(lambda: app.handle_picked_uri(uri))

        android_activity.bind(on_activity_result=on_activity_result)
        app.start()
    else:
        print("Star Chat Android: this build runs on Android only.")
