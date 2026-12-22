#!/bin/sh
# Stands in for Claude Code in tests. Behaviour comes from the "mode" file beside it.
here=$(dirname "$0"); dir=${CLAUDE_CONFIG_DIR:-$here/primary}; mode=$(cat "$here/mode"); id=${mode#*:}
write() {
  cat > "$dir/.claude.json" <<J
{"oauthAccount":{"accountUuid":"$1","organizationUuid":"org","displayName":"User $1","emailAddress":"$1@example.com","organizationType":"claude_max","organizationRateLimitTier":"default_claude_max_20x"},
"cachedUsageUtilization":{"fetchedAtMs":$(date +%s)000,"accountUuid":"$1","utilization":{"five_hour":{"utilization":5,"resets_at":null},"seven_day":{"utilization":40,"resets_at":"2099-01-01T00:00:00Z"}}}}
J
}
echo "$*|$(basename "$dir")" >> "$here/log"
case "$1 $2" in
  "auth login")
    case $mode in
      ok:*) write "$id" ;;
      code:*) printf 'Visit:\nhttps://claude.ai/oauth/authorize?x=1\nPaste code here if prompted > '; read -r code; [ "$code" = GOODCODE ] && write "$id" || exit 1 ;;
      *) exit 1 ;;
    esac ;;
  "auth logout") echo '{}' > "$dir/.claude.json" ;;
  "auth status") echo '{"loggedIn": false}' ;;
  "-p /usage") [ "$mode" = expired ] && exit 0; u=$(sed -n 's/.*"accountUuid":"\([^"]*\)","organizationUuid.*/\1/p' "$dir/.claude.json"); [ -n "$u" ] && write "$u" ;;
esac
exit 0
