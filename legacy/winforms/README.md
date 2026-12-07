# Legacy WinForms client (archived)

The original MagyarTV: a .NET Framework 4.6.1 WinForms app (2018–2019) with a VLC player
(Vlc.DotNet), a TV guide scraped from tv.animare.hu into SQLite, and Quartz-scheduled
recordings stored in the Windows registry. Built with Visual Studio; installer via NSIS.

It is no longer maintained and is kept for reference only. The Python service at the repo
root replaces it. Useful bits:

- `MagyarTV/MediaKlikk.cs`: original channel list and tv.animare.hu channel ids
- `MagyarTV/TVGuide.cs`: tv.animare.hu guide scraper (XPath selectors)
- `MagyarTV/Sqls/CreateSchema.sqlite`: original database schema
