[app]
title = Star Chat
package.name = StarChat
package.domain = com.ahmedgroup.starchat
package.exclusive = True
source.dir = .
source.include_exts = py
version = 1.0.2

requirements = python3,kivy==2.2.1,requests,urllib3,websocket-client,pyjnius,android,arabic-reshaper,python-bidi,six

orientation = portrait
fullscreen = False

android.api = 33
android.minapi = 21
android.ndk_api = 21
android.ndk = 25b
android.archs = arm64-v8a, armeabi-v7a
android.accept_sdk_license = True
android.permissions = INTERNET,RECORD_AUDIO
android.allow_backup = True

# تثبيت فرع python-for-android المستقر (hostpython 3.11 متوافق مع Cython 0.29 وkivy 2.3.0)
p4a.branch = release-2024.01.21

log_level = 2
warn_on_root = 1

[buildozer]
log_level = 2
warn_on_root = 1
