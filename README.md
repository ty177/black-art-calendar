# Black Art Guide calendars

Subscribable calendars of the New York and Los Angeles shows listed in
Ty Ahmad-Taylor's monthly **Black Art Guide** on Substack
(https://tyahma.substack.com).

**Subscribe page:** https://ty177.github.io/black-art-calendar/

How it works:

- Every 4 hours, GitHub runs `bag_calendar.py` (see `.github/workflows/update.yml`).
- It reads the Substack feed, saves each post in `posts/`, and reads the
  "Los Angeles" and "New York City" sections of every saved post.
- Each listed show becomes one all-day event covering its whole run.
  The "Upcoming", "Elsewhere" and "Media" sections are left out.
- The calendars are written to `docs/new-york.ics` and `docs/los-angeles.ics`
  and published with GitHub Pages.
- Lines without dates in parentheses are left out and listed in `skipped-lines.txt`.

Writing tips for the newsletter so shows are picked up:
`Artist: Title at Venue (6 Nov-19 Dec)`. Dates like `until 3 Jan 2027`,
`1-31 Oct` and `24 Apr-ongoing` also work.

Opening days: `venues.json` lists each venue's weekly closed days and holiday
closures (0=Sunday ... 6=Saturday). The month view leaves gaps on closed days.
Galleries not listed there are assumed to be open Tuesday to Saturday.
