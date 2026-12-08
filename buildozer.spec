[app]
title = Live listen
package.name = livelisten
package.domain = org.example
source.dir = .
source.include_exts = py,png,jpg,kv,atlas
version = 0.2
requirements = python3,kivy,requests,urllib3,certifi,charset-normalizer,idna,pyjnius,android
orientation = portrait
fullscreen = 0
android.permissions = INTERNET,SYSTEM_ALERT_WINDOW
android.api = 33
android.minapi = 24
android.build_tools_version = 33.0.2
android.archs = arm64-v8a
android.accept_sdk_license = True

[buildozer]
log_level = 2
warn_on_root = 1
