# Renewal

Keeps the iPhone and iPad apps you built yourself from expiring.

Apps you install with Xcode stop opening when their signing profile or certificate runs out: after a
year with a paid Apple developer account. Renewal is a small background job for your Mac. It checks
every 6 hours, and when an app has less than 30 days left it signs your saved copy again and installs
it over the old one. The app keeps its data.

Your apps are kept as IPAs in a folder on your Mac or on your own server. From a server, the Mac
fetches one only for the minutes a renewal takes.

The library can also hold the files an app needs, such as a game's. If the folder you built the app from is
lost or damaged, Renewal can install the app and its files again from the library alone.

A menu bar app shows which devices and apps are monitored and how long each app has left. The work is done by one Python
file that uses only what comes with macOS and Xcode.

## Install

```sh
git clone https://github.com/Sausagerolls/renewal.git
cd renewal
./install.sh
```

To keep the IPAs on a server you reach with an SSH key:

```sh
renewal library --server user@host /path/to/folder
```

## The app

`install.sh` also builds **Renewal.app** and opens it. Click its icon in the menu bar to see each monitored device, its apps and
the days left; the icon changes to a warning when something needs you. **Open Renewal** shows a window where you can:

- switch monitoring on or off for each device
- see which of your apps on a device are not monitored
- add builds to the library, with **Add App…** or by dropping them on the window
- renew an app now, or check everything
- install an app and its game files on a device that does not have them, or put back only the files

It opens at login; you can switch that off in its window. Renewals go on in the background when the app is closed.

## Use it from a terminal

```sh
renewal add <app or ipa> ...    # put a signed build in the library
renewal status                  # apps, devices and dates
renewal renew <bundle id>       # renew one app now
renewal install <bundle id> --device <UDID>     # install an app and its game files from the library
renewal files <bundle id> <folder> --to Game    # store a folder that belongs in Documents/Game of the app
renewal check                   # what the background job runs
renewal ignore <UDID>           # leave a device alone; "monitor" takes it back
./install.sh uninstall
```

**Run `renewal add` each time you install a new build of an app.** Renewal installs the copy in the
library. If it sees that a device got a different build since, it holds off and shows a notification.

## Game files

The launchers below store your game files for you when they copy them to an iPhone or iPad, if your library is on a
server. They can take many gigabytes, so for a library on this Mac you have to ask for it: set `store_files` to `true`.

- Files that are stored already are not sent again, and every file is checked by its SHA-256, both on the way in and on the way out.
- Renewal never removes stored files. When a file is replaced, the earlier one moves to `<bundle id>.data.previous`,
  so a damaged game folder on your Mac does not cost you the good copy.
- `<bundle id>.data` holds them as ordinary files, with the paths they have in the app's Documents folder.
- Saved games are not stored. Deleting an app from a device deletes the saves in it.

On the way to a device the files pass through your Mac about 1 GB at a time. If its disk is full, set `work_folder` to a
folder on another disk that is formatted for the Mac.

## Once a year: the signing certificate

Renewal shows a notification 45 days before your certificate ends. Then, in Xcode:
**Settings > Accounts > Manage Certificates > + > Apple Development**. Renewal does the rest.

## What you need

- A Mac with Xcode, signed in to your Apple developer account. A free account's 7-day apps are untested.
- Devices paired with the Mac, on the same network or a cable, and unlocked at least once since they started.
- The Mac awake and logged in at some point during the 30 days before an app expires.

## Status

Tested with iOS 27 on one Mac: the background job renewed an app on an iPad connected by cable.
Renewing over Wi-Fi and moving to a new certificate are untested. Renewal signs for development only,
so it does not suit App Store or TestFlight apps.

## Settings

Optional, in `~/Library/Application Support/Renewal/config.json`. The names and defaults are at the
top of `renewal.py`. For example, to renew earlier:

```json
{ "renew_days": 60 }
```

The log is `~/Library/Logs/Renewal.log`.

## Use it from your own build script

After you install an app on a device, run:

```sh
"$HOME/Library/Application Support/Renewal/renewal.py" add "path/to/Your.app"
```

To store files that the app needs as well, send one line for each: the file, a tab, and its path in the app's Documents folder.

```sh
printf '%s\t%s\n' "/games/My Game/data.big" "Game/data.big" |
  "$HOME/Library/Application Support/Renewal/renewal.py" files com.example.app --list
```

These projects do that when you turn on **Keep it from expiring with Renewal**:

- [Generals Launcher](https://github.com/Sausagerolls/generals-launcher): Command & Conquer Generals and Zero Hour on iPhone, iPad, Android and Mac
- [C&C 3 Native](https://github.com/Sausagerolls/cnc3-native): Command & Conquer 3 Tiberium Wars and Kane's Wrath on iPhone, iPad, Android and Mac
- [Red Alert 3 Native](https://github.com/Sausagerolls/red-alert-3-native): Red Alert 3 and Uprising on iPhone, iPad, Android and Mac
- [Dawn of War Native](https://github.com/Sausagerolls/dawn-of-war-native): Dawn of War, Winter Assault, Dark Crusade and Soulstorm on iPhone, iPad and Mac
- [BFME2 Mobile](https://github.com/Sausagerolls/bfme2-mobile): The Battle for Middle-earth II and The Rise of the Witch-king on phones and tablets

Apps made from your own games hold your own game's code or files. Keep the library private.

## Licence

MIT, see [LICENSE](LICENSE).
