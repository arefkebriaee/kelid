"""User guide text (plain data, no Qt). Each topic is (title, HTML body)."""
from __future__ import annotations

TOPICS: list[tuple[str, str]] = [
    ("Welcome", """
<h2>Welcome to Kelid</h2>
<p>Kelid is a desktop client for <b>Redis</b> and <b>Valkey</b>. You can
connect to servers, browse keys, read values, and create and edit keys of every core type. Every server is writable;
Kelid shows the exact command before each write unless you turn that off for a server.</p>
<h3>The 30-second tour</h3>
<ol>
<li>Add a server: <b>Servers › Add server…</b> (Ctrl+N).</li>
<li>Double-click it in the left sidebar to connect. Its databases appear under it.</li>
<li>Keys load into the tree in the middle. Click a key to read its value on the right.</li>
</ol>
<p>Press <b>F1</b> at any time to open this guide.</p>
"""),
    ("Adding a server", """
<h2>Adding and editing servers</h2>
<p>Open <b>Servers › Add server…</b> (Ctrl+N). Select a server and use <b>Edit server…</b> (Ctrl+E) to change it.</p>
<h3>Fast way: paste a URL</h3>
<p>Paste a <code>redis://</code> or <code>rediss://</code> URL into the URL box, for example
<code>rediss://user:password@host:6380/2</code>. Host, port, database, username, password and TLS are filled in for you.</p>
<h3>Fields</h3>
<ul>
<li><b>Name</b>: how the server is shown in the sidebar.</li>
<li><b>Host / Port / DB</b>: where to connect and which database to start in.</li>
<li><b>Username / Password</b>: leave the username empty for the default user. When you edit a server, an empty
password box keeps the saved password.</li>
<li><b>Environment</b>: prod, stage, dev, local or other. It sets the colour stripe and the label at the top of the
server's panel, so you always know which kind of server you are looking at. <b>Color</b> overrides it.</li>
<li><b>TLS</b>: turn on for <code>rediss://</code> servers. Optional CA file, client certificate and key, and a server
name (SNI). <b>Skip certificate verification</b> is insecure: Kelid shows a warning bar on that server's panel.</li>
<li><b>SSH tunnel</b>: for a Redis server you can only reach through an SSH server. Turn it on, enter the SSH server,
user and how to log in: <i>Private key</i> (a key file, plus its passphrase if it has one), <i>SSH agent</i> (uses the key
loaded in your running ssh-agent) or <i>Password</i>. The Host and Port above are the Redis address <i>as the SSH server
sees it</i>, for example <code>127.0.0.1</code> or an internal name. The first time, Kelid shows the SSH server's key
fingerprint and asks whether to trust it; check it against the one your administrator gave you. If the key later
changes, Kelid refuses to connect and tells you. If that was on purpose (the server was rebuilt), use <b>Forget host key</b>
and connect again. If the Redis server sits behind more than one SSH server, press <b>Add jump server</b>: Kelid logs
in to the first one, then through it to the next, and so on (up to four). Each one has its own key check and login. A key passphrase or password is saved only in your keyring. Kelid never reads your <code>~/.ssh</code>
folder by itself and never forwards your agent.</li>
<li><b>Advanced</b>: connect and command timeouts, and the protocol (RESP). Leave it on <i>auto</i> unless a proxy needs RESP2.</li>
</ul>
<h3>Test before you save</h3>
<p><b>Test connection</b> tries the form as it is and tells you what went wrong (refused, DNS, authentication, TLS).
Nothing is saved until you press <b>Save</b>.</p>
<h3>Where things are stored</h3>
<p>Server settings are saved in <code>~/.config/kelid/profiles.json</code> (without passwords).
Passwords go only to your operating system's keyring.</p>
"""),
    ("The sidebar", """
<h2>Servers and databases (left sidebar)</h2>
<ul>
<li><b>Double-click</b> a server (or press Enter, or Ctrl+O) to connect. You can have several servers open at once;
each keeps its own panel.</li>
<li>Under a connected server you see its <b>databases</b> with their key counts. The current one is bold.
Click another to switch to it. The key list reloads for that database.</li>
<li>The database list only includes databases that have keys, plus the one you are in. Kelid reads this from
<code>INFO keyspace</code> because it cannot ask the server for the configured number of databases.</li>
<li><b>Close connection</b> (Ctrl+W) disconnects the selected server and removes its panel.</li>
<li><b>Right-click</b> for a menu: Open, Close, Edit, Delete on a server; Add server on empty space.</li>
<li>If a server is open, <b>Edit</b> asks you to close it first; changes apply the next time you open it.</li>
<li>A coloured bar at the left of each server shows its environment colour.</li>
</ul>
"""),
    ("Browsing keys", """
<h2>Browsing keys</h2>
<p>Kelid lists keys with <code>SCAN</code>, in pages, so it never blocks the server (unlike <code>KEYS *</code>).</p>
<h3>The tree</h3>
<ul>
<li>Keys are grouped into folders by the <b>key separator</b> in their names, a colon (<code>:</code>) unless you change it in <b>Servers › Settings…</b> (the <b>Flat</b> button shows no folders): <code>user:42:profile</code>
becomes <i>user › 42 › profile</i>. The pill on a folder is how many keys are inside.</li>
<li>Click a folder (or press Enter, Space or Right) to open it; Left closes it.</li>
<li>A folder shown as <i>(empty)</i> means that part of the key name is empty, for example <code>a::b</code>.</li>
<li>Leaf rows show a <b>type badge</b> (STR, HASH, LIST, SET, ZSET, STRM) and the <b>TTL</b> (time to expire,
or <i>no TTL</i>). Hover a key to see its full name.</li>
</ul>
<h3>Searching</h3>
<p>Type a pattern in the box and press Enter or <b>Scan</b>. Patterns use Redis glob syntax:</p>
<ul>
<li><code>user:*</code>: every key starting with <code>user:</code></li>
<li><code>*:session</code>: keys ending with <code>:session</code></li>
<li><code>?</code> matches one character, <code>[ab]</code> matches a or b.</li>
</ul>
<p>Narrow patterns are faster on big databases. If nothing matches you get a clear message and a
<b>Clear pattern</b> button.</p>
<h3>Big databases</h3>
<ul>
<li>The footer shows progress ("Loaded N keys of ~M"). Press <b>Stop</b> to stop early; what has loaded stays usable.</li>
<li>Kelid loads at most <b>1,000,000</b> keys per scan. Use a pattern to see the rest.</li>
<li>Up to 300,000 keys are sorted alphabetically when the scan ends; above that they stay in scan order.</li>
<li>The total in the footer is an estimate (<code>DBSIZE</code>); keys can change while scanning.</li>
</ul>
"""),
    ("Reading values", """
<h2>Reading values</h2>
<p>Click a key to see its value in the right-hand pane. The header shows the key, its type, its size and its TTL.</p>
<table cellpadding="4">
<tr><td><b>string</b></td><td>Shown as text; a JSON object or array opens in the JSON view (a setting). The editor's <b>Format</b> button re-indents JSON; nothing is reformatted on its own. Large strings show the first 1 MiB.</td></tr>
<tr><td><b>hash</b></td><td>Table of field / value.</td></tr>
<tr><td><b>list</b></td><td>Table of index / value (first 500 items).</td></tr>
<tr><td><b>set</b></td><td>Table of members (up to 500).</td></tr>
<tr><td><b>zset</b></td><td>Table of member / score, lowest score first (first 500).</td></tr>
<tr><td><b>stream</b></td><td>Entries newest first, 100 per page, with a time range and IDs as dates; a summary; consumer groups, consumers and pending entries. Looking never changes a group. See <b>Stream changes</b> below the table.</td></tr>
</table>
<p><b>Stream changes.</b> <b>Add entry</b> appends to an existing stream; leave the ID empty for an automatic one. Trimming with MAXLEN or MINID removes old entries in the same step. <b>Delete</b> removes the selected entry. In a group's <b>Pending</b> view, select entries and press <b>Acknowledge</b>; an entry that another consumer claimed after you loaded the list is left alone.</p>
<p>When a value is cut off, a note beside the header says how much is shown. Other types (modules, etc.) are not shown yet.</p>
<ul>
<li>Text is decoded as UTF-8. Bytes that are not valid text appear as escapes like <code>\\xff</code>. Right-to-left text
(Persian, Arabic) is displayed correctly.</li>
<li>If the key expired or was deleted while you were looking, you are told. If you click quickly through
keys, only the last one you clicked is shown.</li>
</ul>
"""),
    ("Pub/Sub", """
<h2>Pub/Sub</h2>
<p>The <b>Pub/Sub</b> button under the key list opens a window that listens on its own connection.</p>
<ul>
<li>Choose <b>Channel</b> or <b>Pattern</b>, type the name and press <b>Subscribe</b>. Only messages published from then on arrive. Put quotes around a name to type escapes, as in <code>redis-cli</code>.</li>
<li>The list keeps the newest 10,000 messages or 64 MiB, whichever comes first, and 64 KiB of each payload. Click a message to read it.</li>
<li><b>Pause</b> freezes the list; messages are still received. <b>Clear</b> empties the list and resets the counts.</li>
<li><b>Dropped</b> counts messages that arrived faster than they could be shown. A message that matches two subscriptions is received twice.</li>
<li>If the connection is lost, the list shows where. How many messages were lost cannot be known. Press <b>Resubscribe</b>; Kelid does not do it by itself. A server also disconnects a subscriber that reads too slowly.</li>
<li>Closing the window ends every subscription.</li>
<li><b>Publish…</b> sends a message to one channel. It is sent once: if the connection drops while sending, Kelid cannot tell whether it arrived and does not try again. On a prod server it is always confirmed first.</li>
</ul>
"""),
    ("Safety", """
<h2>Safety</h2>
<ul>
<li>Kelid sends only a fixed list of read commands and a fixed set of typed write commands (edit, create, rename,
delete, expiry, stream add, delete and acknowledge, publish). Anything else is refused inside the app before it reaches the network.</li>
<li>Every edit is checked against what is stored right now. If someone else changed the value, you get a conflict
dialog instead of a silent overwrite. A write is never sent twice; if the reply is lost, Kelid says the outcome is
unknown and can check it.</li>
<li>Each write shows its exact command first. In the server settings, or with the checkbox on the preview, you can
turn the preview off for one server. Overwrite questions and typed confirmations for deleting on a prod server stay.</li>
<li>Reads are bounded (1 MiB for strings, 500 items for collections) so a huge value cannot freeze the app or the server.</li>
<li>The <b>environment label and colour</b> at the top of each panel tell you whether you are on prod, stage, dev or local.
Use <i>prod</i> for production servers, so they always stand out.</li>
<li>Every write is recorded in the command log and in an audit file (key and sizes, never the value).</li>
<li>Passwords are stored only in the OS keyring, never in files or logs.</li>
</ul>
<p>Scanning a very large production database still costs the server some work. Prefer narrow patterns there.</p>
"""),
    ("Keyboard shortcuts", """
<h2>Keyboard shortcuts</h2>
<table cellpadding="4">
<tr><td><b>Ctrl+N</b></td><td>Add server</td></tr>
<tr><td><b>Ctrl+O</b></td><td>Open (connect to) the selected server</td></tr>
<tr><td><b>Ctrl+W</b></td><td>Close the selected connection</td></tr>
<tr><td><b>Ctrl+E</b></td><td>Edit the selected server</td></tr>
<tr><td><b>Delete</b></td><td>Delete the selected server</td></tr>
<tr><td><b>Ctrl+,</b></td><td>Settings: rows per page, history size, key separator, fold level, keys per SCAN, value font, JSON view</td></tr>
<tr><td><b>Ctrl+Q</b></td><td>Quit</td></tr>
<tr><td><b>F1</b></td><td>Open this guide</td></tr>
<tr><td><b>Ctrl+F</b></td><td>Focus the key pattern box</td></tr>
<tr><td><b>Enter</b></td><td>Scan (in the pattern box)</td></tr>
<tr><td><b>F5, Ctrl+R</b></td><td>Refresh the key list (while the reconnect banner shows, they mean Retry now)</td></tr>
<tr><td><b>Shift+F5</b></td><td>Reload the open value from the server</td></tr>
<tr><td><b>Ctrl+Shift+L</b></td><td>Show or hide the command log (View menu)</td></tr>
<tr><td><b>Esc</b></td><td>Clear the pattern; press again to move to the key tree</td></tr>
<tr><td><b>↑ ↓</b></td><td>Move through keys</td></tr>
<tr><td><b>→ / ←</b></td><td>Open / close a folder</td></tr>
<tr><td><b>Enter, Space</b></td><td>Open or close the selected folder</td></tr>
<tr><td><b>Ctrl+C</b></td><td>Copy the selected key's name</td></tr>
<tr><td><b>Ctrl+Shift+N</b></td><td>Stream: add an entry (in the dialog: add a field)</td></tr>
<tr><td><b>Ctrl+Delete</b></td><td>Stream: delete the selected entry (in the dialog: remove the field)</td></tr>
<tr><td><b>Ctrl+Shift+A</b></td><td>Stream: acknowledge the selected pending entries</td></tr>
<tr><td><b>Ctrl+M</b></td><td>Pub/Sub window: publish a message</td></tr>
<tr><td><b>Ctrl+Return</b></td><td>Add or publish from its dialog</td></tr>
</table>
"""),
    ("Troubleshooting", """
<h2>Troubleshooting</h2>
<p>If a server cannot connect, its panel shows what went wrong and a <b>Retry</b> button; the sidebar shows a red note.</p>
<table cellpadding="4">
<tr><td><b>Connection refused</b></td><td>Nothing is listening at that host and port. Check the address and that the server is running.</td></tr>
<tr><td><b>DNS failure</b></td><td>The host name cannot be resolved. Check spelling, VPN and network.</td></tr>
<tr><td><b>Timed out</b></td><td>A firewall may be dropping packets, or the server is overloaded. Raise the connect timeout under Advanced if the link is slow.</td></tr>
<tr><td><b>Authentication failed</b></td><td>Wrong username or password. Edit the server and enter the password again.</td></tr>
<tr><td><b>SSH: host key changed</b></td><td>The SSH server shows a different key than the one you trusted. Make sure that is expected (ask your administrator), then use <b>Forget host key</b> in the server's SSH group.</td></tr>
<tr><td><b>SSH: login refused / passphrase wrong</b></td><td>Check the SSH user, the key file and its passphrase, or that the agent holds the right key (<code>ssh-add -l</code>).</td></tr>
<tr><td><b>SSH: no agent found</b></td><td>Kelid looks for the agent only in <code>SSH_AUTH_SOCK</code>. Start one and add a key with <code>ssh-add</code>, or pick another login method.</td></tr>
<tr><td><b>TLS error</b></td><td>Check the CA file and server name. Plain servers must have TLS off, TLS servers must have it on.</td></tr>
<tr><td><b>No permission (NOPERM)</b></td><td>The user's ACL does not allow a read command Kelid needs. Ask for read access to SCAN, TYPE, TTL and value reads.</td></tr>
</table>
<h3>Other tips</h3>
<ul>
<li>A database that is not in the list simply has no keys right now.</li>
<li>Kelid does not update by itself: keys that others add or delete appear after you press <b>Refresh</b> (F5), and a value
is read again with <b>Reload</b> (Shift+F5) or by clicking the selected key once more. The labels <i>Last scanned</i> (under the list)
and <i>Read</i> (above the value) show how old what you see is, and turn amber when it gets old.</li>
<li>Refresh keeps your place: the old list stays usable while it scans, then it is swapped in with your selection,
open folders and scroll position kept. A bar at the bottom shows progress, and Stop cancels and keeps the old list.</li>
<li>No keys but you expected some? Check you are in the right database, and clear the pattern.</li>
</ul>
"""),
]
