[app]
title = Star Chat
package.name = StarChat
package.domain = com.ahmedgroup.starchat
package.exclusive = True
source.dir = .
source.include_exts = py
version = 1.0.0

requirements = python3,kivy==2.2.1,requests,urllib3,idna,chardet,websocket-client,pyjnius,android,arabic-reshaper,python-bidi,six

orientation = portrait
fullscreen = False

android.api = 31
android.minapi = 21
android.ndk_api = 21
android.archs = arm64-v8a, armeabi-v7a
android.accept_sdk_license = True
android.permissions = INTERNET,RECORD_AUDIO
android.allow_backup = True

# إبقاء الشبكة سليمة (TLS) - شهادات requests تعمل عبر certifi
log_level = 2
warn_on_root = 1

[buildozer]
log_level = 2
warn_on_root = 1
