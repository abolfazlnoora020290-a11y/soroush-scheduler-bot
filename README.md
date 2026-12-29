# Soroush Channel Scheduler

A first implementation of a Soroush Plus bot for scheduling messages to a channel.

## Railway variables
- `BOT_TOKEN`: Soroush Plus bot token. Keep it secret.
- `SOROUSH_API_BASE`: defaults to `https://api.splus.ir/bot`.
- `DB_PATH`: defaults to `/data/bot.sqlite3`.

## Setup
1. Deploy this repository to Railway.
2. Set `BOT_TOKEN` in Railway Variables. Never commit the token to GitHub.
3. Add the bot to your channel manually and grant permission to publish.
4. Send `/start` to the bot in a private chat.
5. Send the channel ID, then send the post content, then choose a delay such as `10m`, `1h`, or a clock time such as `18:30`.

## Important limitations
- The bot cannot join a channel using an invite link. A channel administrator must add it manually.
- The implementation uses `getUpdates`, `sendMessage`, and `copyMessage`. Their request/response shapes must be validated against the current official API with a live bot token.
- The first release schedules messages sent to the bot in a private chat. It does not yet include a graphical menu, editing/cancelling individual scheduled jobs, or automatic channel-admin verification.
- Times entered as `HH:MM` are interpreted as UTC in this initial build. Relative delays are timezone-independent.
- Mount a persistent Railway volume at `/data` so scheduled jobs survive restarts.
