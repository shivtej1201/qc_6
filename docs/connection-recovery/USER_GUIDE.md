# When QC loses its database connection: user guide and troubleshooting

QC keeps its results in a PostgreSQL database. If that database stops answering (it was restarted, the computer
slept, a network link dropped, the server is busy), QC **pauses** the work in progress and **carries on by itself**
when the database is back. You do not need to press anything, and nothing already saved is lost.

## What you see

**A banner above every screen**, while the connection is lost:

> ▲ Paused: connection lost — QC lost its connection to the database (since 09:37:28).
> Work in progress is paused and resumes automatically when the connection is back. Nothing already saved is lost,
> and there is nothing you need to press.
> ▲ Paused: connection lost **Check 1** (check id 1) — paused at 09:37:29 · 30 of 30 pages saved, 0 to go ·
> reconnection attempt 2 · lost: the database (PostgreSQL)

For each paused piece of work it shows:
- **what** it is: a check or a report, with its id;
- **when** it paused;
- **how far** it got: the pages already saved and how many are left;
- **how reconnecting is going**: which attempt this is and when the next one is due;
- **why** it paused: the kind of connection error.

The badge says **Paused: connection lost** between attempts and **Reconnecting** during an attempt.

**On the Live crawl screen**, the check shows *Paused: connection lost*, never *Running*. Pause, Resume and Cancel are
hidden while it waits for the connection, because it resumes on its own. The page figures are the ones the worker saved last.

**When the connection is back**, the banner turns green for a few seconds ("Connection restored. Paused work is
resuming automatically from where it stopped") and the screen reloads its figures. The check carries on from its last
saved step under the same check number. Afterwards the Live screen notes "This check paused once because the database
connection was lost, and resumed by itself", and the check's timeline lists the outage with its times.

**If the database stays away for a long time** (15 minutes by default), the check stays paused and QC keeps trying
about once a minute. The banner says the database has been away for a long time and that nothing is marked failed.

**If QC itself can't be reached** (its window was closed or it is restarting), the banner says "This page can't
reach the QC web app" and keeps trying.

## What is not a connection loss

A website that is slow, refuses a connection or answers with an error is a **result of the check**, not a lost
connection. Such pages are listed as failed, with QC's usual retries and pauses between requests. Other checks are not paused.

## Restarting QC while the database is away

You can close and start QC again during an outage. If QC was used with this data folder before, the start window
says:

> The database isn't answering (127.0.0.1:5432). QC was used with this data folder before, so it waits for the
> database and starts by itself when it is back; checks that were paused carry on. Ctrl+C to stop.

When the database answers, QC starts and the paused check is taken up again from its saved pages. Because its worker was
restarted, this counts as one of the check's three attempts. Waiting for the database, however long, uses none of
them: only closing QC (or a crash) does.

## Troubleshooting

| You see | What to do |
|---|---|
| The banner stays on *Reconnecting* for minutes | Check that PostgreSQL is running. Windows: Services, "postgresql-x64-16". macOS: `brew services list` or Postgres.app. Linux: `systemctl status postgresql`. QC reconnects by itself as soon as it answers. |
| *The database has been away for a long time* | The same as above. Nothing is lost while you fix it; QC tries once a minute. |
| The start window says it is waiting for the database | Start PostgreSQL; QC continues by itself. To give up, press Ctrl+C. |
| The start window says "PostgreSQL isn't running" and QC stops | This is a first start with no database: install or start PostgreSQL as the message says, then start QC again. |
| *This page can't reach the QC web app* | QC's window was closed or QC is restarting. Start QC again; the page continues by itself. |
| A check shows *Failed* after outages | QC never fails a check because of a lost connection. A check fails only for another error, shown under *Why it stopped*, or after its worker process was killed three times. *Retry from where it stopped* resumes it. |
| Banner details are missing ("Details of paused checks are shown on the computer QC runs on") | Open QC on the computer it runs on. Other computers see only that the database isn't answering. |

## Settings (optional)

| Setting | Default | What it changes |
|---|---|---|
| `QC6_DB_RETRY_BASE_S` | 1 | First wait between reconnection attempts (seconds) |
| `QC6_DB_RETRY_CAP_S` | 30 | Longest wait between attempts |
| `QC6_DB_RECOVERY_WINDOW_S` | 900 | After this long, attempts slow to one every `QC6_DB_SLOW_RETRY_S`; the work stays paused |
| `QC6_DB_SLOW_RETRY_S` | 60 | Wait between attempts after the recovery window |

The worker log has one line per event (`connection_event {...}`): connection lost, operation paused, each
reconnection attempt, connection restored, operation resumed, recovery window exceeded. It never contains passwords
or connection strings.
