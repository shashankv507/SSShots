# Using SSShots from your phone

SSShots keeps running on the laptop and does all the work: AI suggestions, previews, renders. Your phone opens the same
pages in its browser from anywhere, through **Tailscale**, a free private network between your own devices. The app is
never on the public internet and no router port is opened.

There are two locks:
1. **Tailscale**: only devices signed in to your Tailscale account can reach the laptop at all.
2. **SSShots' own sign-in**: a phone must be paired once (a QR code shown on the laptop) before it can do anything.

The laptop itself needs no sign-in.

Status (PLAN_003): built: the sign-in and access checks (R1), the job queue that survives restarts (R2), and the phone
layout with finger editing (R3), and sending photos and videos from the phone (R4). Next: light previews and downloads
(R5), auto-start and keeping the laptop awake (R6). See [USAGE.md](USAGE.md#the-ui) for using the pages on a phone.

## One-time setup

### 1. Tailscale on both devices
1. Install Tailscale on the laptop (<https://tailscale.com/download>) and on the phone (Play Store), and sign in with
   **the same account** on both.
2. In that account (Google, Microsoft, GitHub…) turn on **two-factor authentication**.
3. In the Tailscale admin console (<https://login.tailscale.com/admin>):
   - **Settings → Device approval**: on. A new device must then be approved by you.
   - **Settings → Key expiry**: leave on.
   - **DNS → HTTPS certificates**: enable (Tailscale Serve needs it; your laptop's name, such as
     `laptop.tail1234.ts.net`, is then listed under *Machines*). This name is published in public certificate logs;
     it reveals nothing else.

### 2. Allow only the phone, only to SSShots (recommended)
Tailscale's default rules let all your devices reach each other on every port. In **Access controls**, replace the
rules with these, using the two devices' Tailscale addresses from *Machines* (100.x.y.z):

```json
{
  "hosts": { "phone": "100.x.y.z", "laptop": "100.a.b.c" },
  "acls": [ { "action": "accept", "src": ["phone"], "dst": ["laptop:443"] } ]
}
```

Port 443 is where Tailscale Serve answers (next step). With this rule, nothing else on the laptop is reachable from the
phone, and no other device reaches the laptop. Add rules back if you use Tailscale for anything else.

### 3. Start SSShots with phone access
```powershell
uv run ssshots ui --remote
```
It serves the laptop on `http://127.0.0.1:8765` as before, and the phone side on `127.0.0.1:8766`, which only Tailscale
forwards to. Both ports are fixed: if one is busy, SSShots stops with a message instead of choosing another (Tailscale
would point at the wrong one). Other ports: `--port 9000 --remote-port 9001`.

The startup lines show the phone's address. If the laptop's Tailscale name couldn't be found, set it once:
`uv run ssshots remote host laptop.tail1234.ts.net`, or type it under **⚙ → Phone access → Settings**.

### 4. Publish it to your phone with Tailscale Serve
In a terminal on the laptop (once; it stays on after restarts):
```powershell
tailscale serve --bg http://127.0.0.1:8766
```
`tailscale serve status` shows it; `tailscale serve reset` turns it off. Use `127.0.0.1`, not `localhost`.
If `tailscale` isn't found, give its full path. In PowerShell:
`& "C:\Program Files\Tailscale\tailscale.exe" serve --bg http://127.0.0.1:8766`; in the Command Prompt (cmd), the
same without the leading `& `. The first request after this can time out while Tailscale gets the certificate; try again.
Don't use `tailscale funnel`: that would put SSShots on the public internet.

### 5. Pair the phone
On the laptop: **⚙ Settings & diagnostics → Phone access → Pair a phone** (or `uv run ssshots remote pair` in a
terminal). Scan the QR code with the phone's camera, with Tailscale on in the phone. The phone signs in and stays signed
in for 30 days from its last use. Add the page to the home screen if you like (browser menu → *Add to home screen*).

The code is shown once. A new code replaces the old one; phones already signed in stay signed in.

## What a phone may do
Everything in SSShots' own pages, except things that reach outside SSShots:
- It can't browse the laptop's folders or open the folder window. It can add a project only from the photo folders
  you list under **Phone access → Settings** (or `ssshots remote folders D:\Photos`); with none listed, it works with
  existing projects only.
- Jobs started from the phone can use only files inside the project (styles, music, labels).
- It can send its own photos and videos (**＋ From phone**). They're stored in a new folder under
  *Pictures/SSShots from phone* (or where **Phone access → Settings** says), or in a `From phone` folder inside an open
  project; nothing on the laptop is ever overwritten. See [USAGE.md](USAGE.md#the-ui).
- *Phone access* itself and the API explorer are laptop only.

## If the phone is lost
1. On the laptop: **Phone access → Lost a phone? Sign out every phone** (or `uv run ssshots remote reset`). Every
   phone is signed out at once and the pairing code stops working.
2. In the Tailscale admin console, remove the phone from *Machines*.
3. Pair your new phone.

One phone can also be signed out alone from the *Phones signed in* list.

## Optional: only your Tailscale account
Tailscale tells SSShots which account each request comes from. Under **Phone access → Settings → Only these Tailscale
accounts**, enter your account's login; requests from any other account (for example a device shared into your
network) are refused even with a valid sign-in.

## Keep the laptop safe
- Windows firewall on; run SSShots as your normal user, never as administrator.
- Screen lock and BitLocker on the laptop; screen lock on the phone.
- Keep Windows, Tailscale and SSShots' packages updated.

## Where things are kept
The pairing code and the phones' sessions are stored only as hashes in `%LOCALAPPDATA%\SSShots\remote.json`, outside
the project folder and Git, together with the phone-access settings. Photos and videos sent from the phone are in
`Pictures/SSShots from phone/<project>` (pieces of a file still arriving: a hidden `.ssshots-partial` folder there,
cleared after 2 days).

## Troubleshooting
| Problem | Fix |
|---|---|
| The phone can't open the address | Tailscale on in the phone? `tailscale serve status` on the laptop shows the forward to `127.0.0.1:8766`? SSShots started with `--remote`? The laptop awake? |
| "Phone access is off" | SSShots was started without `--remote` (or Serve points at the laptop's own port 8765). |
| "SSShots doesn't answer to this address" | The laptop's Tailscale name isn't set or changed: `ssshots remote host <name>`. |
| "That code isn't right" | Make a new code on the laptop; each new code replaces the last. |
| "Too many wrong attempts" | Wait the minutes shown (5 wrong codes per 15 minutes). |
| Signed out after a month | Sessions end 30 days after the last use: pair again. |
| "Not enough space on the laptop" | Free some space: 10 GB always stays free, plus the file's size. |
| Slow on mobile data | Tailscale may be relaying the connection: on the laptop, `tailscale ping <phone name>` says *via DERP*. Turning on UPnP on the home router usually allows a direct connection. Videos are downloaded before they play, so they don't stall. |
| Sending stopped when I switched apps | Android pauses pages in the background: open it again and choose the same files; it continues where it stopped. |
