APPLY HELPER - opens your queued job applications in a browser you can see, on your own PC.

1. Install Python 3.11 or newer (python.org), ticking "Add python.exe to PATH".
2. On the job finder site, Account page: fill in "Apply profile" and click "Make a helper key".
3. Double-click start-helper.cmd. The first time it installs what it needs (a minute or two)
   and asks for the helper key: paste it (right-click pastes) and press Enter. It keeps the key in
   helper-key.txt; delete that file to change it. Leave the window open while you apply.
4. On a job page, click "Apply with the helper". Within 15 seconds Edge opens the job, fills your
   name, email and the like from your apply profile and attaches your CV. Then it asks the site for the
   rest of the form: your saved answers first, then the site's AI, which answers from your CV and that
   job. AI answers are outlined in orange: check them. Personal questions (salary, visa, notice period,
   gender, consent boxes...) are left for you unless you saved your own answer on the Account page.
   A blue bar at the top tells you what it did and what it left.
5. YOU check everything, log in or solve a CAPTCHA if asked, and press the site's Submit button.
   The helper never presses Submit. Then click "I applied" (or "Skip this job") on the blue bar.

YOUR ANSWERS FILE: "Job Finder answers.txt" on your Desktop holds your answers for form questions, one per
line:  keywords = answer   (e.g.  notice period = 1 month). A question containing all the keywords is filled
at once, without the AI. The AI's answers and what you type into forms are added to it by themselves. Change
any line and save: the helper sends it to the site before its next job (it's also on the Account page).

UPDATES: before it starts and before each job, the helper checks the site for a newer version. If there is
one, it downloads it, checks every file, keeps your helper key and browser profile, and starts again by
itself. If the site can't be reached it carries on with the version it has.

Your Applications page on the site shows every application and its status.
Edge keeps a separate profile in the browser-profile folder, so sites you log in to stay logged in.

CAPTCHAS: with "Skip sites with a CAPTCHA" on (the site's Settings page), the helper skips a job as soon as a
CAPTCHA shows ("I'm not a robot", a picture puzzle, "verify you are human"), marks that site's domain, and every
queued job going to that domain is skipped too. Off: it stays on the page for you to solve the CAPTCHA.

BY ITSELF: with "Send applications by itself" on (Settings), the helper fills each form, waits for the AI's answers,
presses the site's Submit / Next button, and marks the job "applied" when the site says thank you. Without it, you
press Submit and the helper still notices the thank-you page (no "I applied" click needed). Drop-downs made by web
frameworks (React-Select, MUI, select2, Workday...) are opened, read and answered too.

THE TERMINAL shows, for each form: the empty questions it read (type, label, choices), what it filled from the
answers map on this PC (and why: same question, keywords, or how close), what it sent to the site and when, and
each answer as it arrives with the seconds since sending. The map on this PC is answers-map.json in this folder:
it takes the site's map at every sync and every answer the site, the AI or you give, and is never overwritten.

GOING SLOWLY AND RECORDING (Settings -> Applying on the site):
- "Seconds between fields" (2 to start): the helper scrolls to each field, fills it, and waits that long, so you
  can watch, judge and record it. 0 = as fast as it can. A running helper picks a change up within 30 seconds.
- "Save screenshots of each application" (on): half-size screenshots after every field, new page and Send click,
  and every 5 seconds while it waits, in recordings\<date time company - job>\ in this folder, with notes.txt
  (what happened at each one) and frames.txt (the timings). About 20 KB a screenshot, 0.5-1.5 MB per application.
  With ffmpeg installed (winget install Gyan.FFmpeg) it makes video.mp4 there by itself (about 0.2-0.6 MB).
  By hand, inside the folder:
    ffmpeg -f concat -i frames.txt -vf "scale=trunc(iw/2)*2:trunc(ih/2)*2,fps=10,format=yuv420p" -c:v libx264 -crf 32 video.mp4
  (the helper itself also fits every frame to one even size; it remakes missing or failed videos when it starts)

RECORDINGS are sorted by how each application ended: recordings\applied, recordings\captcha-skipped and
recordings\failed-skipped (failed, skipped for another reason, or closed). Old ones are sorted at the next start.
FAILED FORMS (not CAPTCHAs) are also kept on the site's "Failed forms" page with the questions read, the answers and
where they came from, whether each went in, what stayed empty, the last page and what the helper printed.

LIVE PREVIEW: every screenshot is also sent to the site, where the Matching jobs page plays them back (rewind, 1x to
100x, full screen). The site keeps the last minutes you choose there; screenshots older than 2 minutes are shrunk.

ON THE SERVER (the owner's queue only, for now): the site's server runs this helper too, with --on-server: a browser
nobody sees (Playwright's Chromium), always sending by itself and skipping CAPTCHAs. Pause or start it on Matching jobs.
A helper on a PC and the one on the server can run at the same time: they never take the same job.
LIVE SCREEN (on the server, Settings -> "The apply helper on the server: a live screen"): the helper starts a virtual
screen (Xvnc) and opens a real browser window on it (server_screen.py). Matching jobs shows that screen as it is now;
"Take control" lets you click and type in it while the helper waits, "Hand back" lets it carry on.
