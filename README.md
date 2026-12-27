# Navodaya JSA Monitor — GitHub Actions + Telegram

Checks the Important Notices popup at https://navodaya.gov.in/nvs/ on a 15-minute schedule using Python and headless Chromium. No always-on laptop or paid server is required. Standard GitHub-hosted runners on a public repository are free, subject to GitHub's terms and limits.

## 1. Push to your empty repository

Extract this archive to a new folder. Open PowerShell or VS Code's terminal in that folder. Replace the example repository URL with the actual one you created:

```powershell
git init
git add .
git commit -m "Set up NVS Telegram monitor"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/YOUR_REPOSITORY.git
git push -u origin main
```

Use your normal GitHub authentication flow. If the remote already contains a commit, clone it and copy these files into that clone (including the hidden .github folder) instead. Do not force push. Alternatively create the files using GitHub's web editor; make sure the workflow is at .github/workflows/monitor.yml.

## 2. Telegram setup

1. Create a bot with https://t.me/BotFather using /newbot.
2. Open your bot's private chat and send /start.
3. Get your private chat ID via Telegram's official getUpdates API. Avoid sharing your token in chat, screenshots or source code. For a secure local one-time lookup, open PowerShell and use:

```powershell
$token = Read-Host "Bot token" -AsSecureString
$plain = [System.Net.NetworkCredential]::new("", $token).Password
try {
    $reply = Invoke-RestMethod "https://api.telegram.org/bot$plain/getUpdates"
    $reply.result | ForEach-Object { $_.message.chat } | Where-Object { $_ } | Select-Object id,type,first_name
} finally {
    Remove-Variable plain,token -ErrorAction SilentlyContinue
}
```

Look for your private chat ID. If no chat appears, send your bot a new message and retry. Do not post the token anywhere or put it in a public commit.

4. In your GitHub repository go to **Settings → Secrets and variables → Actions → New repository secret**. Add:
   - TELEGRAM_BOT_TOKEN = bot token from BotFather
   - TELEGRAM_CHAT_ID = your own chat ID

## 3. Run and verify

Open **Actions → NVS JSA Monitor → Run workflow** on the default branch. Select the test-only checkbox to send a Telegram test without accessing NVS. Then run the workflow again with test-only unchecked. Review the notice list in the job logs and compare with the official website. The first successful scan sends a startup message plus existing JSA matches, then saves the baseline. Subsequent scans send alerts only for new or changed titles/links. No local Python installation is needed for cloud execution.

The workflow requests contents: write for its built-in GITHUB_TOKEN to commit seen.json. If the state push is denied, check Actions permissions and branch rules. Do not add a personal access token or weaken unrelated protections. The monitored state contains only hashes and health counters. No Telegram credentials, chat ID or personal information belongs in this file.

## 4. Configure filters or frequency

Default mode: all new notices, with JSA-labelled alerts for direct matches. This helps catch general notices about selected candidates. To restrict future alerts to JSA titles/URLs, create a repository variable called NOTICE_MODE with value jsa under Settings → Secrets and variables → Actions → Variables.

The cron expression '7,22,37,52 * * * *' checks four times each hour. GitHub scheduling is best-effort; runs may be delayed or skipped. Public repository scheduled workflows may be disabled after 60 days of inactivity. Check the Actions page occasionally. Avoid excessively frequent scraping. Public repositories expose source and workflow logs. Use a private repository only if its usage fits your included minutes and your budget settings.

## 5. Limitations

The parser is based on the user-provided popup screenshot and the site's JavaScript-rendered homepage shell. The live popup couldn't be verified in the build environment. A missing/empty popup is a failure, not a negative result. Three consecutive failed checks trigger a Telegram warning; a successful later run reports recovery. If Telegram fails, the relevant matching notice is not marked as delivered. Telegram and Git commits are separate operations, so a crash after sending but before saving/pushing may cause a repeat alert. Only the homepage popup is checked. PDF contents or replacements under identical titles and links are not inspected. A notice posted and removed between checks can be missed.

To stop, disable the NVS JSA Monitor workflow from Actions.

## Files

- .github/workflows/monitor.yml — GitHub scheduler and state push
- nvs_jsa.py — scraper, parser, keyword matcher
- cloud_monitor.py — one-shot scan, Telegram, persistent state
- requirements.txt — Python dependencies
- seen.json — starting history
- test_monitor.py and test_cloud.py — offline tests (no live messages)
- .gitignore — excludes local secrets files and Python cache

All 17 offline tests pass. The live website and actual Telegram delivery must be verified on the first GitHub run.
