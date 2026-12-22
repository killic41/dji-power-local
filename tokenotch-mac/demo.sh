#!/bin/zsh
# Captures de l'app avec un compte inventé. À lancer seulement sur une machine jetable (CI) :
# le script écrit ~/.claude.json et un faux « claude ».
set -e
[[ -n "$CI" ]] || { echo "Réservé à la CI"; exit 1; }
cd "${0:A:h}"; out="$PWD/build/captures"; mkdir -p "$out" ~/.local/bin
printf '#!/bin/sh\nexit 0\n' > ~/.local/bin/claude; chmod +x ~/.local/bin/claude
data() { python3 - "$1" "$2" > ~/.claude.json <<'P'
import json,sys,time,datetime as d
w,s=map(float,sys.argv[1:]); n=d.datetime.now(d.timezone.utc)
at=lambda h:(n+d.timedelta(hours=h)).isoformat(timespec="seconds")
L=lambda p,h:{"utilization":p,"utilization_precise":p,"resets_at":at(h)}
print(json.dumps({"oauthAccount":{"accountUuid":"x","displayName":"Alex Exemple","emailAddress":"alex@example.com","organizationType":"claude_max","userRateLimitTier":"max_5x"},
"cachedUsageUtilization":{"accountUuid":"x","fetchedAtMs":time.time()*1000,"utilization":{"five_hour":L(s,2.6),"seven_day":L(w,61),
"seven_day_breakdown":{"rows":[{"key":"a","display_name":"Claude Code","percent_of_limit":w*.7},{"key":"b","display_name":"Chats","percent_of_limit":w*.3}]}}}}))
P
}
shot() { # nom, options
  build/Tokenotch.app/Contents/MacOS/Tokenotch --open --snapshot "$out" ${@:2} & pid=$!
  sleep 4.1; screencapture -x "$out/$1-ecran.png" || true
  sleep 1.2; for f in panel menubar; do mv "$out/$f.png" "$out/$1-$f.png"; done
  sleep 2.5; cat "$out/check.txt"; kill $pid; wait $pid || true
}
data 46 38; shot sombre --dark; data 46 38; shot clair --light
data 92 78; shot alerte --dark; data 92 78; shot alerte-claire --light
rm ~/.claude.json; shot connexion --dark
sips -s format png Resources/AppIcon.icns --out "$out/icone.png"
