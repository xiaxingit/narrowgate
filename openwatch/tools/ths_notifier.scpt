on run
    display notification "THS Monitor 通知助手已启动" with title "THS Monitor" sound name "Glass"
end run

on open location notificationURL
    set notificationTitle to queryValue(notificationURL, "title")
    set notificationBody to queryValue(notificationURL, "body")
    set notificationSound to queryValue(notificationURL, "sound")
    display notification notificationBody with title notificationTitle sound name notificationSound
end open location

on queryValue(notificationURL, keyName)
    return do shell script "/usr/bin/python3 -c 'import sys, urllib.parse; parsed=urllib.parse.urlparse(sys.argv[1]); values=urllib.parse.parse_qs(parsed.query); print(values.get(sys.argv[2], [\"\"])[0])' " & quoted form of notificationURL & " " & quoted form of keyName
end queryValue
