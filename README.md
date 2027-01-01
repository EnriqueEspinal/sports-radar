# Sports Radar Cloud (separate from the Mac version)
1. Create a new public GitHub repository and upload everything in this folder, including .github.
2. Settings > Pages > Source: GitHub Actions.
3. Settings > Secrets and variables > Actions: add NTFY_TOPIC (use a NEW topic name). Optional: PANDASCORE_TOKEN.
4. Actions tab > radar > Run workflow. Your site is https://YOURNAME.github.io/YOURREPO/
5. Friends: open the site in Safari, Share > Add to Home Screen. For alerts, install ntfy and subscribe to the topic.
6. Widget: paste scriptable_widget.js into Scriptable, set SITE, add a Scriptable widget.
Never upload your .env file. GitHub pauses schedules after 60 days without repository activity.
