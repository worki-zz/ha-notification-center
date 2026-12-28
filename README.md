# Notification Center

A Home Assistant integration that manages every notification of your home in one place: when it shows, how it looks, which channels it uses (lights, speakers, phones), and when it goes away.

> **Status: early development (0.x).** The engine, the Overview and the editor, the dashboard cards, and the light, speaker, siren and push channels all work. Until 1.0 the data model may still change; each release in the [changelog](CHANGELOG.md) says what changed.

## Requirements

- Home Assistant 2026.11.0 or newer.

## Installation

### Marketplace (HACS)

1. In Home Assistant open **Settings → Marketplace** (HACS before Home Assistant 2026.11).
2. Open the menu, choose **Custom repositories**, and add `https://github.com/worki-zz/ha-notification-center` with the type **Integration**. Custom repositories need a GitHub connection, which the Marketplace asks for the first time.
3. Find **Notification Center** in the list and download it. The Marketplace installs and sets it up; no restart is needed.

**Updating:** after the Marketplace downloads a new version, restart Home Assistant. Until then the previous version keeps running.

### Manual

1. Download `notification_center.zip` from the [latest release](https://github.com/worki-zz/ha-notification-center/releases/latest).
2. Unpack it into `config/custom_components/notification_center/`.
3. Restart Home Assistant, then go to **Settings → Devices & services → Add integration** and choose **Notification Center**.

The release zip contains the built frontend. The repository itself does not, so copying the source folder without building it gives an empty Overview.

## Concepts

A few words are used the same way everywhere, in the Overview and in this document:

- **Notification:** what you set up in the editor: a message with its steps, buttons and channels. It belongs to a **category**, which gives it its defaults (buttons, audience, channels, colour).
- **Step:** one stage of a notification. It says when it starts, when it is done, what it shows and who gets it. Several steps make a sequence, for example a reminder that gets louder.
- **Active notification:** the live result of a step, one for each time it is active (a step started by its entities has one for each entity). It is active, snoozed or closed (done or dismissed). Snooze wins: a snoozed notification that is triggered again, or whose Schedule or Repeat comes round again, stays snoozed (its message and data are updated, its Expiration stays) and comes back when the snooze ends. *Run now* still shows it at once.
- **Dashboard notification:** a notification as the Dashboard channel shows it, in the Overview and in the dashboard cards. The push is not one.
- **Home mode:** the house's current situation (Home, Away, a night mode, ...), set in the settings. It decides which channels send.
- **Audience:** who gets the notification in each state: each person is *At home*, *Asleep* or *Not home*. The home mode and the audience both have to allow a channel: the home mode is checked first.
- **Channel:** a way a notification reaches people: the Dashboard, Push or a light, speaker or siren. A channel sends in the home modes ticked for it.
- **Conditions** (*If the conditions are not met: Wait until they are met / Don't activate*) and **Done when** (and **Dismiss when**) decide whether a notification is shown and when it closes.

## What you get

- **Overview:** the sidebar entry *Notification Center*. Every user can open it. See [The Overview](#the-overview).
- **Dashboard cards**, in the dashboard's card picker: *Notification Center* (`custom:notification-center`), every active notification, and *Notification* (`custom:notification-center-card`), one notification. The integration loads them on every dashboard, so you do not add a resource by hand. See [The Notification Center dashboard card](#the-notification-center-dashboard-card) and [The Notification dashboard card](#the-notification-dashboard-card).

- **A sensor per notification:** `sensor.nc_<name>`, for example `sensor.nc_dishwasher`. Its state is the most important state of its notifications, in this order: `active`, `waiting` (activated, but waiting until its Conditions are met), `snoozed`, `upcoming` (a scheduled step due today), `done` (today), `scheduled` (due after today), `idle` or `disabled`. The Notification badge and the Notification details use the same order. The attributes tell the number of active notifications, the active step, the entities of a step started by its entities, the message, the snooze end, the last done time and `icon_color`: the colour of the state (active: the notification's colour, a system colour's name or `#rrggbb`; snoozed `orange`; upcoming and scheduled `purple`; done `green`; anything else `grey`). The status chips of the Notifications list and the editor use the same colours, but show *Active* in green. Home Assistant itself does not colour a sensor's icon by an attribute; a card or a template can use it. The entity id stays when the notification is renamed.
- **`sensor.notification_center`:** the number of active notifications, with the current mode, the counts per category, the top notification, `upcoming` (the notifications snoozed until a time today and the scheduled steps due today) and `scheduled` (the same after today) as attributes, as the Overview's Upcoming and Schedule count them for everyone.
- **`calendar.notification_center`:** a diagnostic entity, always off (so it stays out of the Activity log). The occurrences of the scheduled steps, as all-day events on the day they are due. The time of day (At) and the expiry only tell when the notification shows and goes away.
- **Actions:** `notification_center.trigger`, `done`, `clear`, `snooze`, `set_last_done` and `undo` (as Undo in the [Notification details](#notification-details): a notification done or dismissed today comes back open and muted, a scheduled step closed before it was due goes back to the Schedule; it fails when there is nothing to undo, and takes `due` too). They target the sensor of a notification and take the step number (`step`, default 1) and, for a step started by its entities, its `entity`. With nothing open on a scheduled step, `done`, `clear` and `snooze` act on its next occurrence, as Done, Dismiss and Snooze on Upcoming do (a `snooze` duration counts from when it is due). For calls that may be sent twice (a retry, another app), `due` (the day of the occurrence meant) makes `done`, `clear` and `snooze` fail and change nothing when that occurrence is already closed or has moved on, and `only_open: true` makes them fail when nothing is open:

  ```yaml
  action: notification_center.trigger
  target:
    entity_id: sensor.nc_doorbell
  data:
    message: "Someone is at the door"
    data:
      visitor: "{{ states('sensor.doorbell_last_person') }}"
  ```

- **Todo app:** a step whose **Todo app** channel is on (see [Todo app](#todo-app)) is given to a todo app as tasks. A notification becomes a task when the channel sends it, as a push is sent (a ticked home mode, the delay, the audience); from then on it stays a task until it closes, whatever the home mode does. A scheduled step is a task ahead of time. `notification_center.get_tasks` (an action with response data, for scripts and other integrations) returns `source` (Notification Center's own `name`, `icon` and `color`, for the todo app to show) and `tasks`: one per notification of the step that is open, or done or dismissed today, and one per next occurrence of each scheduled step with nothing open (`status` `upcoming` or `scheduled`, with `due`), as Upcoming and the Schedule show them. Each task has a `key` (notification, step, entity and the day of the occurrence; it stays the same when an upcoming occurrence becomes active), `notification_id`, `step_id`, `step` (its number, for the actions), `entity`, `sensor`, `title` (the notification's name), `message`, `info`, `data`, `icon` (an `mdi:` name, or null) and `color` (`#rrggbb`, or null), `category` (`id`, `name`, `icon`, `color` as `#rrggbb`, and `tag` when *Category as tag* is on), `status`, `due`, `active_since`, `snoozed_until`, `closed_at`, `closed_by`, `expires_at`, `last_done`, `schedule` (the step's schedule as stored), `list` and `assignee` (the todo entity and person a task starts with, from the step's channel settings or its category's), `buttons` (`done`, `dismiss`: whether the step has the button switched on; `snooze`: its snooze times) and two paths: `details_path` opens the Notification details on the Overview, `editor_path` the notification's editor (admins only). The event `notification_center_task_updated` fires whenever a task changes (`key`, `task`, `removed: false`) or goes away (`task: null`, `removed: true`: the channel switched off, deleted, or a closed one after midnight). Nothing fires at a start of Home Assistant: read `get_tasks` then. The todo app closes, snoozes and takes back tasks with `done`, `clear`, `snooze` and `undo`, with `due`.
- **Automation triggers and conditions:** *Notification state* (a notification or one of its steps became active, done, snoozed or dismissed, one or more of these states; as a condition *Is* or *Is not* (`state` or `not_state`) and also "within the last …") and *Notification entities state* and *Notification entities numeric state* (an entity listed in a notification gets a state, or gets above or below a limit), in the automation editor.
- **Repairs and diagnostics:** problems such as a missing entity are listed in Settings → Repairs; diagnostics can be downloaded from the integration's menu, with people and push services redacted.

Open notifications, snoozes and last done times are kept in `.storage/notification_center.runtime`, so they survive a restart. Removing the integration also deletes its stored data.

## The Overview

The **Overview** shows the active notifications meant for you, with their buttons. Below them, under *Upcoming*, the scheduled steps due today, the notifications waiting until their *Conditions* are met (*Shows when Put out the bin is done* for one Notification state condition, else *Shows when the conditions are met*) and the notifications snoozed until a time today in one list, by time, in a neutral colour, with a line that tells when they come. Upcoming shows a notification when its Dashboard channel is on in at least one home mode and you are in its Audience in at least one state (the home mode and your person state now do not count). **Schedule** lists the scheduled steps due after today and the notifications snoozed until after today (*Snoozed until …*), by their next day, under *This week*, *Next week*, *This month*, *Next month*, *This year* and *Next year* (only the ones with something in them); tomorrow's steps read *Tomorrow* with their time; **Done today** the notifications done today. A scheduled step is meant for its day; its time only says when it reaches you. So a step that is not due yet shows the buttons its notification would show (with their label and icon), except Mute, and can be marked *Done* already: it shows in Done today like any done notification, a calendar step skips its next occurrence, and an "after last done" step counts from now. *Dismiss* skips the occurrence without doing it: a calendar step comes back at the following occurrence, an "after last done" step keeps its last done time and comes back one interval after the occurrence that was skipped (due Thursday, every 3 days, dismissed on Tuesday: next Sunday); it does not show in Done today. *Snooze* moves the occurrence, counted from when it is due: *3 hours* brings it three hours after its time, *Tomorrow* the next day at the same time (snoozed again, from the time it now comes). A custom button runs its Home Assistant actions and then sets its state the same way (no entity action, no status actions). A notification waiting for its *Conditions* is not shown among the active ones but under Upcoming. A scheduled step whose Notification state or Notification entities conditions are not met is left out of Upcoming and Schedule until they are (for example *Bring back the bin* until *Put out the bin* is done; a Notification state's *Within* is checked for the due time). Other conditions (entity states, time, sun, template) decide only when it is due, so the step stays on the Schedule; its details say *Conditions not met now* while an entity state does not match. Administrators find the settings behind the gear in the header (see [Settings](#settings)).

### Notification details

The details of one notification (one step, one entity), laid out like Home Assistant's more info dialog: a big icon in the notification's colour (or the still of the step's Image, see below), the top row (label · data), the message and the Info line, the status as a badge with its time (none while active, the buttons take its place; *Snoozed until 13:00*, *Waiting* (the conditions are not met), *Upcoming 19:00* when due today, *Scheduled Tue 10:00* when later (with *Conditions not met now* while an entity condition does not match), *Done 14:05*, *Dismissed 11:20*, *Idle*, *Disabled* for a switched off notification or step), and the buttons in the editor's order. Snooze with several times is a row of plain buttons under them, one for each time, each as wide as its icon and text, centred (with one time, a button of the group). The buttons are coloured as on the notification: its colour while active, grey while snoozed or waiting. Without a notification the step's own message shows, its templates rendered. A scheduled step that is not due yet has the buttons it shows on Upcoming. **Undo** brings a notification done or dismissed today back as it was, muted, so that no push, light, speaker or siren goes off again; no status actions run. It is not offered when the step has a newer notification, its Expiration has passed, or it was never active. A dismissed notification stays for the details until midnight.

A step with an **Image** (a camera or image entity, in the Message block) takes a still when the notification becomes active. The details show it in place of the icon: a camera's live view while the notification is active, and the still once it is not, so the details and the push show the same moment; a click on the still opens the entity. Stills are kept for a week and served only to logged-in users (the push uses a signed address).

Everyone can open it: the icon of a notification (on the Overview, in Upcoming and on the dashboard cards, whatever its Tap does), the Navigation *Notification details* of a button or the Tap (where it is pressed), a tap on a push, or a link `/notification-center?details=<notification id>&step=<step id>&entity=<entity id>` (step and entity optional; a notification's sensor works too). When the link names several open notifications, a short list lets you pick one. With nothing open it shows the notification closed today, else the next scheduled step, else the first step.

The header button opens the **Notification status**: the status (*Active*, *Scheduled*, ...), Active since and Last done; the Trigger, Schedule or Repeat (with a frequency entity the row opens it), the Conditions (their number), the listed entity and the Expiration; the Steps; and for an active notification one block per channel type with the people or devices and what each channel and audience says (*Waits for Night mode · Not in the audience while not home*). The editor's and the list's *Status* open it too.

## Settings

The settings use Home Assistant's own layout and elements, with the tabs (with icons) in the header as on the Devices & services page. **Notifications** lists every notification with its category (and its number of steps), and a status chip: *Active*, *Upcoming* (due today), *Snoozed* or *Disabled*. Search and the *Category* filter chip narrow the list; drag a row by its handle to reorder (not while filtering). The row menu is the editor's menu (see [The notification editor](#the-notification-editor)), without *Edit in YAML*; *Run now* runs the first step there. **Categories** lists the categories in alphabetical order, with their number of notifications under the name; *Add category* and a row open the category editor (see [Categories](#categories)). **General** is laid out like Home Assistant's System settings, with a short line under each name: **Home modes** (see [Home modes](#home-modes)), **People** (see [People](#people)), **Light** (see [Light](#light)) and **Sound** (see [Sound](#sound)), then in a second block **Colors** (see [Colors](#colors); under it the number of custom colours, *1 custom*), **Snooze** (a dialog with *Default time*, the time a notification snoozed to another day comes back, 8:00 by default) and **Import and export** (a dialog: *Export* downloads the YAML configuration, also in the Companion app, *Import* replaces it after downloading the current one), and the version. Under Home modes is their number (*5 modes*). The others open as a page of their own, with its header and what it does at the top.

### Categories

The category editor is a page: in the header *N notifications* (the Notifications list filtered to this category) and the ... menu, the same as a row's in the Categories list: *N notifications*, *Duplicate* (a copy named *… (copy)*, at the end of the list) and *Delete*. A category that still has notifications cannot be deleted; the dialog offers *View notifications*. The General category cannot be deleted. Under the header a preview of the notification.

- **Settings:** the name (required) and **Icon** on the first row; **Color**, **Highlight** and **Chime** on the second. *Color* is a system colour or a custom colour of the Colors page (the system colours first), *Default (Amber)* when the category has none; each light shows it as its Colors tab sets it. *Highlight* is a dropdown: *Default (Normal)*, *Pulse*, *Glow* or *Alert*, the styles of a dashboard notification; an active notification shows it, and every highlight but Normal makes the lights pulse (*Notification Pulse*), or show their effect. *Chime* is what the speakers play (*Default* is the built-in chime); it shows only when there is a speaker. A new category starts with the General category's settings, audience and channels.
- **Interactions:** the category's Tap behavior, built-in buttons and its own custom buttons (*Add button*), with their label, icon, Snooze options, push setting, Navigation and Actions (not *Run … actions*, which is the notification's), and the Tap behavior (see [Buttons](#buttons)); an *Entity action* there means each notification's own entities. Its notifications follow these switches until a notification switches a button itself (switching it back to the category's value follows the category again). The General category has only Done switched on (*Mute*, the built-in button that stops the lights, speakers and sirens, starts off in every category).

- **Channels:** a table with a tick per home mode (Home first, then the Home modes list's order) and a pencil per channel. A channel sends in the ticked home modes; with no tick it is off, and a warning shows when no channel sends. The dialog has **Modes** and, under a line, **Settings**: *When* is Immediately or Delayed (with a *Delay* beside it), counted from when the notification becomes active (for example the Dashboard at once, a light after 10 minutes, a push after an hour). On a phone each channel is a row with a summary (*Home, Away · Immediately*) that opens the dialog. The channels are the **Dashboard** (the Overview and the dashboard cards), **Push** (the phones of the people, see [Push](#push)), then every light, speaker and siren of the General settings, each with its entity's icon. A device channel's dialog has a play icon in its header, **Test**: it runs the device once with the settings shown, regardless of the mode and *When*. A speaker's Settings also have a row of *Repeat*, *Every* and *Times* under *When* (it wraps on a phone): *Repeat* is Once; Loop, again and again without a pause; or Recurring, every *Every* (1 hour by default). *Times* is how many times it plays in all; empty, it repeats until the notification is done or muted. Below come *Volume* (empty: the one set for the speaker under Sound, shown in the field), a *Play chime* switch (on by default; off, the speaker only reads the message) and a *Read the message* switch, which when on shows three ticks under *Read*: Name, Message (always) and Info. Push has *Priority* under *When* and two play icons (see [Push](#push)).
- **Audience:** every person of Home Assistant with three ticks: **At home** (at home and awake), **Asleep** (at home and asleep, see [People](#people)) and **Not home**. A person gets the category's notifications while in a ticked state; with nobody ticked nothing is sent (a warning says so). A person who is not listed (added later) gets what the listed people have in common.

A channel of an active notification sends when the current mode is ticked, its delay has passed and a person of the audience is in a ticked state (a channel for one person, such as the Dashboard, asks each person). When one of these becomes true later (the mode changes, the delay ends, someone comes home or wakes up), the channel sends then, while the notification is still active. *Run now* and the trigger action follow the same rules. The diagnostic sensor `sensor.nc_channel_dashboard` counts the notifications the Dashboard shows; `upcoming` counts what shows under the Overview's *Upcoming* for anyone: the active notifications it holds back, the notifications snoozed until a time today and the scheduled steps due today; `scheduled` the snoozed notifications and scheduled steps after today (the Schedule). The held back notifications are also counted by what they wait for: `upcoming_waiting_for_<mode>_mode` for each mode (a notification ticked in two modes counts in both), `upcoming_waiting_for_delay` and `upcoming_waiting_for_audience`. `off` counts the notifications with no mode ticked, which never show. `sensor.notification_center` counts every active notification. Each light, speaker and siren has a diagnostic sensor too, `sensor.nc_channel_<light|speaker|siren>_<object id of its entity>`, named after the channel as the settings show it (its entity's name, *Kitchen strip channel*), with the same attributes and `muted`.

A notification uses its category's buttons live: in its Interactions they are in their own blocks, with amber icons. Everything of the category's button applies until the notification sets its own: the switch, the label and icon (their placeholders show the category's), *Show in push* (a dropdown whose first option, *Default (On)*, follows the category; X clears an own choice), the Navigation, the Snooze options and each of the actions on its own. A row with own settings has a restore icon beside its pencil that brings back the category's settings; the dialog has the same icon in its header, and an *Enabled* switch at the top. A category's custom button cannot be deleted in a notification, only switched off; deleting it in the category turns it into an own custom button of every notification that used it. Moving a notification to another category does the same with the old category's custom buttons.

### Home modes

A home mode tells which channels deliver a notification (the Channels table of the categories). Only one home mode is active at a time: the first in the list whose condition is true. Its condition is an entity state or a template (a `toggle` condition in YAML still works). **Home** without a condition is always true: it is shown on top but checked last, so it applies when no other home mode does. Home with a condition is a normal row that can be dragged like the others. When no home mode is active, the page says *No active home mode* and only the channels ticked in at least one home mode send. The active home mode has an *Active* chip. (In YAML and in the code they are still `modes`.)

*Add home mode* has two steps: the home mode is saved first with the same channels as Home, then the next dialog lists the channels to switch on for it in every category (it starts with Home's and cannot be skipped). The dialog of a home mode has its name, its icon and its condition, also for Home.

### Light

The lights of the Light channel: lights and switches (a lamp on a plug). *Add light* is a button like Home Assistant's *Add target*, which opens an entity picker: the light is added at once with the default settings, then asks which home modes it sends in, the same in every category (each category can change it later). A row shows *Brightness 70% · Dim: 30% · Highlight: Notification Pulse*; its pencil opens the light's dialog; its entity cannot be changed (delete it and add another). The dialog's fields follow what the light can do:

- **Settings:** *Brightness* (70% by default), *Color temperature* for a white-only light (empty, shown as *Default*: its own), *Highlight effect* (*Notification Pulse*: a second at the brightness and a second at half of it; a switch turns on and off or an effect of the light when it has effects), *When the notifications end* (*Go back to the previous state*, the default, or *Turn off*: a light used only for notifications, whose changes by hand are not followed; the row then shows *Off at the end*), and **Dim when dark**: an illuminance sensor (empty: no dimming) with *Dim below* (30 lx) beside it, *Dim brightness* (30%), and *Measure illuminance continuously* (on by default: follow the sensor while the light is on; off, it is read when the light turns on, for a sensor the light shines on).
- **Colors** (colour lights): each system and custom colour as this light shows it, in a *System colors* and a *Custom colors* list, with a picker, a restore icon for a changed one (an unchanged one reads *Default (255, 193, 7)*) and a Test per row. A lamp has no grey, so Light grey, Grey and Dark grey are white by default. Tests one after the other bring the light back to how it was before the first.

A light shows the colour of the first notification it sends, in the order of the Notifications list, and goes back to how it was (also after several colours) when no notification sends any more. If you change the light meanwhile (turn it on or off, or change its brightness or colour away from what was sent), your change stays; a light that becomes unavailable and comes back is not a change by hand: it shows the notification again. A light that is unavailable when it should go back does so when it is available again, also after a restart. A switch turns on, or pulses (on and off) for a highlighted notification. The play icon in the header tests the light with the settings shown.

### Sound

The speakers and the sirens are two lists, *Speakers* and *Sirens*, with a line between the rows. *Add speaker* and *Add siren* below them are buttons like Home Assistant's *Add target*, which open an entity picker: the device is added at once with its defaults (a select first asks which option sounds), then asks which home modes it sends in. A row's pencil opens the device's dialog; its entity cannot be changed.

- **Speakers:** a media player with an optional *Volume* (empty, shown as *Default*: its volume stays). A speaker that can announce plays the chime over what it plays; another one stops, plays the chime and gets its volume back.
- **Sirens:** a siren (with tone, volume and duration when it has them), a switch, or a select with a *Sound option* and a *Stop option* (such as a smoke alarm's siren select).

Below them, two rows:

- **Chimes** opens its own page: the built-in sounds (Chime, Attention, Doorbell, Alarm, Indoor alarm) and your own, any media of Home Assistant's media browser. Drag the rows to set their order in the chime lists (alphabetical by default). Each row has a play button that plays the sound on this device (again stops it), and an own chime a pencil that opens its dialog.
- **Read the message** opens a dialog: the text-to-speech service that reads the message aloud, and its language (empty: the service's own; X clears it).

A speaker plays the chime once when a notification starts to send there, then reads the message if asked, and repeats if set. A siren sounds while a notification sends. A button's **Mute** action stops the lights, speakers and sirens of the notification; the notification stays.

### Colors

The colours of the categories and notifications. *System colors* shows Home Assistant's system colours as a palette (the name shows on hover); they cannot be changed. *Custom colors* lists your own colours below it. *Add color* and the pencil of a custom colour open its dialog: *Name* and the colour. A custom colour shows in every Color field, after the system colours, and on each light's Colors tab, where the light can show it with its own RGB. Deleting a custom colour gives its categories the default colour and its notifications their category's.

### Todo app

The page of the todo app (another app that shows the notifications as tasks, see *Todo app* under [What you get](#what-you-get)). **Category as tag** (off by default): the category's name goes to the todo app as a tag. Which notifications show there is set by the **Todo app** channel, in the Channels of each category and step: its ticks and *When* as any channel's, and in its dialog **List** (a to-do list entity; empty: the todo app's default list) and **Assignee** (a person; empty: nobody), the values each task starts with (the todo app can change both per task). When the todo app tells who sees a list (`shared_with`: Home Assistant user ids, `shared_with_unmapped`: the number of people without a user, on its to-do list entity), the dialog warns about everyone who sees the list but is not in the audience of the category or step; it only warns. A step follows its category key by key. The channel's icon and colour are the todo app's own when its integration gives them (`app_icon`, `app_color` on its to-do lists).

### People

Every person of Home Assistant is listed, with their state now as a chip (At home green, Asleep deep purple, Not home grey) and *Sleep when …* under the name, followed by the person's phone (*· Dora iPhone*). The pencil opens the person's dialog:

- **Sleep:** when the person is asleep, like a home mode's condition: None, an entity's state or a template (a `sleep_entity` or `toggle` from older YAML still works, as State *on*). Asleep counts only at home: a person not at home is Not home.
- **Push:** *Device*, the notify action the person's pushes go to (the phones of the Companion app first, then the other notify actions), and its *Type*: iOS, Android or Other (title and message only). A Companion app phone sets the type by itself; it can be changed. The play icon right of the title sends a test push to this device. One device per person.

### Push

The Push channel sends a notification to the phones of the people (set on the People page). It is a row of the Channels table after the Dashboard, switched off (no mode ticked) in the existing and in new categories until you tick it. Like the other channels it sends in the ticked home modes, after its delay, to each person of the audience who is in a ticked state and has a phone. Someone who arrives home or wakes up later gets it then; a push already sent stays when the person leaves.

- **Content:** the notification's name as the title, the message, and the Info line on its own line. On iOS the notification's icon in white on its colour, as a round picture; on Android the icon in the status bar and the colour. With an Image and its *Show in push* the push carries the still taken at activation (it waits for it, at most 10 seconds, and goes without it if the camera fails). Pushes of a category are grouped together.
- **Priority** (in the channel's dialog): *Silent* (no sound, it waits in the list), *Normal*, *Time-sensitive* (through Focus and Do Not Disturb) or *Critical* (sounds even when the phone is muted). On iOS this is the interruption level. On Android *Normal* goes to a notification channel named after the category; *Silent*, *Time-sensitive* and *Critical* go to the shared channels *Silent*, *Time-sensitive* and the alarm stream. Time-sensitive and Critical arrive at once; a Critical push cannot be swiped away until the notification ends. An Android channel keeps its sound and importance from when it was first created (change them in the phone's settings); renaming a category removes its old channel.
- **Keep push when closed** (in the channel's dialog, off by default): when the notification is done, dismissed or ends (its expiration, or its entity no longer matches), the push is not taken away but silently replaced by one without buttons. Its last line says how it closed: *Done by Dóra at 14:32*, *Dismissed at 14:32*, *Ended at 14:32*. A tap opens the Notification details. Snooze and Hide while still take the push away, and a later step's push replaces it as usual.
- **Buttons:** the switched-on buttons with *Show in push*, in the order of the editor (iOS shows them all, Android the first 3). Snooze snoozes for its *Snooze for*. Pressing a button on the phone works as on the notification, as the person who pressed it (*Done by …*). A button with a Navigation (More info, Navigate or Notification details) opens the Overview, which does the rest.
- **Tap:** a tap on the push opens the notification's [details](#notification-details) on the Overview. While the Tap does something (actions, a status, or a More info Navigation), a tap on the push does that and opens the Overview; a Navigate opens its page.
- **One push per notification and phone:** a later step replaces the earlier one (a Critical push on iOS is removed first, since iOS cannot replace it). The text of a sent push does not change. The push goes away when the notification is done, dismissed, snoozed or waiting for its conditions, and comes back when the notification does. It stays on a mode or presence change and on Mute.
- **Test:** the channel's dialog has two play icons: one sends a test to your own phone (your user's person), the other to every phone the notification can reach (the people of its audience with a phone). The People dialog tests one device.

The diagnostic sensor `sensor.nc_channel_push` counts the notifications on the phones, with `last_sent_<person>` and the Dashboard sensor's counts. A person whose notify action is missing shows up in Repairs. The Companion app allows about 500 pushes a day per phone (critical pushes do not count). On iOS a removed push may stay if the app was not used for a while.

### The notification editor

Laid out like the automation editor: the name and status in the header, Undo and Redo (Ctrl+Z, Ctrl+Y), the Enabled switch (saved at once) and the menu, the same as the row menu of the Notifications list: *More info* (the sensor's dialog, where its entity id can be changed), *Status* (the Status dialog), *Run now for me* (the selected step, like the Trigger action with *Only me*: only your own person gets it, on the Dashboard and on the phone, the lights, speakers and sirens stay quiet) and *Run now for everyone*, *Dismiss notifications* (dismisses the open and snoozed notifications of every step; a scheduled step that is not active keeps its next occurrence; in the editor of a notification with several steps also *Dismiss notifications (step 2)*, only the selected step's), *Duplicate* (a disabled copy), *Edit in YAML* (the whole notification in Home Assistant's YAML editor, as it is saved; *Edit in visual editor* goes back, and Undo and Redo work in both), *Disable* and *Delete*. Under the header a preview of the selected step's notification, with the templates rendered for the first listed entity. Save appears when something changed; leaving asks first.

- **Settings:** name, category and icon on the first row; **Color**, **Highlight** (*Normal*, *Pulse*, *Glow* or *Alert*) and **Chime** (when there is a speaker; *None* plays nothing) on the second. Left empty, they come from the category: each list starts with *Default (value)*, the category's (Color with its swatch); choosing it, the category's value, or X on an own one, goes back to the category's.
- **Entities:** single entities and entity groups (a domain with an optional device class, floors, areas and labels). Entities are named as in Home Assistant's pickers, with their area and device; the pencil edits or deletes. Each group is its own list, always open, and each of its entities can be switched off on its own, and opens its dialog where each entity action shows the group's until it is changed for that entity (`member_actions`, it replaces the group's; the restore icon beside the button brings the group's back); *Add new matching entities* off keeps the entities that matched when it was saved. A group that matches nothing yet is fine.
Back (the browser's or the phone's) closes an open dialog first.

- **Steps**, as tabs, with Add step and a menu (Run this step for me or for everyone, Step status, Dismiss this step's notifications (only its open and snoozed ones), Duplicate, Move left or right, *Snooze when* and *Mute when* to switch those blocks on or off, Disable, Delete). Each step has (in this order: Message and Interactions, then the status blocks Activation, Done when, Dismiss when, Snooze when and Mute when, then Channels and Audience; each block starts with a line on what it is about, such as *How the notification is delivered in each home mode*). A block with content has its name in the text colour and its icon in the primary colour; an empty one is grey. The status blocks have tabs (*Triggers*, *Conditions* in Activation, *Actions*), each with a count when it has content (*Actions · 2*) and its own line under the tabs (*When the notification is done by itself, without a button*; *Runs when the notification is done*), and a closed one shows a line of what it holds (*2 triggers · 1 condition · 2 actions*):
  - **Message:** the message, the Info line, the entity parameters `{Floor}`, `{Area}`, `{Device}`, `{Device class}` (by its Home Assistant name, such as Moisture), `{Entity}` (its own name, without the device's name in front, as Home Assistant shows it), `{State}`, and the *Data* after the label: empty for nothing, *Notification* (active since, last done), *Entity state* (the active entity unless another is chosen; the state (default), an attribute, last changed or last updated) or *Custom* (a text, templates work), and the *Image* (a camera or image entity whose still the details and the push show; *Show in push*). Without a Data or an Image they sit at the end of the Info row; once set each has its own row. `{Floor}` shows only when there are floors.
  - **Activation** (`activation` in YAML): the *Triggers* tab (or *Schedule*, *Repeat*): at the top *Notification entities*, shown when the notification lists entities: *State* (is or is not some states) or *Numeric state* (above or below a number or an entity's value, or a template), of the state or an attribute, with For. Every entity gets its own notification when it starts to match. Left empty it is not used; a new notification whose entities are all on or off starts with *Is on*. It is the first trigger in YAML. From step 2, *Notification state* comes next: *Step* (by name, the previous one at first, or *Any step*), *State* (one or more of Active, Done, Dismissed, Snoozed: reaching any of them) and *For*; it is a Notification state trigger on this notification, stored after Notification entities, and left without a state it is not used. Below it Home Assistant's trigger editor (none means only the Trigger action activates it); the Notification entities and Notification state triggers and conditions there take any notification (this one at first) and show the same compact forms. *Schedule* (the calendar) or *Repeat* (after last done). Both show when they come next; Repeat's next time can be set with the pencil (it is stored as the last done time). To close a notification nobody did, use *Expiration* in Dismiss when.
    Its *Conditions* tab (`conditions` in YAML): one set of conditions (Home Assistant's condition editor; from step 2 with *Notification state* at the top, as in Activation, stored as the first condition; as a condition its *State* is *Is* or *Is not* one or more states (`state` or `not_state`: *Is not* Active and Snoozed with Any step is true while no step is active or snoozed; Any step of this notification leaves out the step itself), and it chooses *Now, for at least* (in the state now) or *Within the last* (reached the state within that time, even if it has left it since: Done and Dismissed with Now count only today's notifications, so use Within for one done yesterday evening; with *Is not*, *Now* has no duration and *Within the last* is true when none of the states was reached within that time)) and one choice, *If the conditions are not met*: *Wait until they are met* (the default, `hide_while_not_met: true`: the notification is activated waiting (status *Waiting*, listed under Upcoming), shows while they are true and waits again whenever they are not; a scheduled one waits like this until Expiration closes it) or *Don't activate* (`activate_only_while_met: true`: the step is activated only when they are true at that moment, and once active it stays, unless Done when closes it *When the activation is no longer true*, on a scheduled step too; a calendar step skips that occurrence, an after last done step is due again the next day at its time). For a scheduled step, *Done* with *Now* counts on the day it is due; use *Within* for the day before (the editor says so). Its *Actions* tab: see Status actions below.
  - **Done when:** at the top *Expiration* (`done_when: {expires: ...}`, default *Not in use*): *After* a duration from when the notification became active, or *On day* (the same day or some days later) at a time; it closes the notification as done, whatever activated it. Below it Home Assistant's trigger editor, and above that, when Notification entities is set at the top of Activation, the activation has a State trigger with a target state (`to` / `not_to`), a Numeric state trigger or a Template trigger, or the Conditions are used at the activation, *When the activation is no longer true* (`activation_conditions_no_longer_true`: an entity's notification closes when that entity stops matching; a notification closes when the entity that fired its State or Numeric state trigger leaves the target state or range, or its Template trigger is no longer true, at once and also after a restart; a missing value (unavailable) keeps it; only the trigger that activated it last counts, so a time or event trigger never closes it; a notification closes when the Conditions are no longer met).
  - **Dismiss when:** *Expiration* at the top, as in Done when, dismisses the notification instead (`dismiss_when: {expires: ...}`; when both have one, the earlier one counts). Below it Home Assistant's trigger editor; one of its triggers closes the notification as dismissed (not done, so the last done time stays).
  - **Snooze when** and **Mute when** (optional, `snooze_when` and `mute_when` with `enabled`): switched on with their tick in the step's menu. Their triggers snooze the notification (for the *Snooze for* of the step's Snooze button) or mute it (its lights, speakers and sirens stop, it stays). Snooze when's Actions tab can also *Run the Activation actions again when the snooze ends* (`rerun_activation`). Switched off, a block is hidden and keeps what it holds, but nothing of it runs; the menu shows how much it holds (*Snooze when · 2*).
  - **Status actions** (the *Actions* tab of each status block, `actions: {entity_action, ha_actions}`): they run whenever a notification reaches that status (active, done, dismissed, snoozed, muted), whatever caused it: a trigger, a button on the dashboard or in the push, an Expiration, the integration's own action or an automation; for a notification of entities, for each entity. *Run the entity action* first runs the entity's action of that block (set in the Entities block), then the Home Assistant actions. Templates get `status` and `cause` (`cause.source`: trigger, button, push, expiration, action, schedule or snooze_end; `cause.button`, `cause.user_id` and `cause.person` when known) besides the usual variables.
  - **Interactions:** *Tap behavior* on its own, then *Buttons*: the built-in buttons (*Done*, *Dismiss*, *Snooze*, *Mute*), the category's custom buttons and the notification's own custom buttons (*Add button*). A row opens the button's dialog; its switch turns it on or off. See [Buttons](#buttons) and [Categories](#categories).
  - **Channels** and **Audience:** the category's tables, as the step changes them. A step stores only what differs (a row set back to the category's values follows it again): a changed person row or channel row has a restore icon, which brings back the category's settings of the whole row at once. In the channel's dialog the restore icon in the header does the same and the one beside *Home modes* restores the ticks; every setting starts with *Default (value)*, the category's (for example *Default (Delayed, 1 hour)*), or shows it as its placeholder (*Volume*). On a phone each channel row has a pencil, and the restore icon when it is changed. The Audience title shows how many people get the step (2/3).

Inside a notification, the Notification state trigger with no notification means this one, and its step is given by number; they are stored by id, so they keep pointing to the same step.

## Buttons

A notification's buttons work the same in the Overview and on both dashboard cards. A button's dialog has two tabs.

**Settings** (how and where it shows):

- **Enabled** and **Show in push** (on by default for every button; Android shows at most 3).
- **Navigation** (`navigation`): off, or where the button takes the user on the device where it was pressed: *More info* opens the entity's dialog (the chosen entity, else the notification's entity, else the notification's sensor), *Navigate* opens a page, *Notification details* opens the [Notification details](#notification-details) of the notification where it is pressed. The Tap's Navigation is also what a tap on the push opens.
- **Snooze options in the Dashboard** (the Snooze button, `snooze`): the times offered besides *Snooze for* when the button is pressed on the dashboard: 15 and 30 minutes, 1, 2, 3, 6 and 12 hours, Tomorrow, 2 and 3 days, Weekend (the next Saturday; not offered on a Saturday or a Sunday), 1 and 2 weeks and 1 month (by default 3 hours and Tomorrow besides 1 hour). With none ticked, the button snoozes at once, and a short line under the title shows its Snooze for (*Default (1 hour)*), which opens the Actions tab.
- **Label** and **Icon** (empty: the category's, else the default, shown as the placeholder).

**Actions** (what it does), in the order they run:

1. The button's own actions, only on a custom button (**Button actions**) and the Tap (**Tap actions**): *Entity action*, the listed entity's own action for that button (set in the entity's or entity group's dialog under *Entity actions*), then any number of Home Assistant actions.
2. **Notification state**: *Unchanged*, *Done*, *Dismiss*, *Snooze* (for its **Snooze for**, 1 hour by default) or *Mute* (stops the lights, speakers and sirens; the notification stays). Fixed on the built-in Done, Dismiss, Snooze and Mute buttons; chosen on a custom button and the Tap.
3. The actions of the step's status block of that state (Done when, Dismiss when, Snooze when, Mute when), while **Run … actions** (`run_state_actions`, on by default; only in a notification) is on. Its line names the block; switched on, *Show Done actions* (and so on) saves the button and opens that block's Actions tab. Snooze when and Mute when may be off, then the switch is off too and switching it on switches the block on.
4. The Navigation, on the device where it was pressed.

The entity action and the Home Assistant actions run in Home Assistant, as the user who pressed the button. An action that cannot run is skipped, and the others still run.

**Inheritance:** a category's buttons are what its notifications start from, key by key: the entity action, the Home Assistant actions, the Notification state, the Navigation, *Snooze for*, the Snooze options and the Tap's *Tap runs* each follow the category until the notification sets them (*Default (…)* in a list, a restore icon beside a switch or a list). The restore icon in the dialog's header brings back the whole button (in a category: the built-in settings).

**Tap behavior:** what a tap on the notification does, switched on in the category or the notification. *Tap runs* is *Its own actions* (the Actions tab, as a custom button's) or *Same as* another switched-on button (for example Done); when that button is switched off later, a warning says so (it then falls back to the Tap's own actions). By default the Tap does nothing.

A tap on a dashboard notification (or on the push) runs its Tap behavior while the Tap is switched on. The buttons are always in the order: Snooze, own buttons, Done, Dismiss. A step's Audience and the Dashboard channel decide who sees the notification: each user sees the notifications meant for their person in their current state; a user without a person sees what at least one person of the audience gets. Held back notifications show under *Upcoming* on the Overview, with what they wait for: *Shows 7:41* (the delay), *Shows in Home or Away mode*, *Shows when you arrive home, wake up or leave home*; a user without a person sees the names (*Shows when Anna or Béla arrives home*), or *someone* with more than three people. The Activity log names the user who changed a notification's state.

## The Notification Center dashboard card

The dashboard card that shows every active notification of the Notification Center on a dashboard, in list order, with working buttons. It hides itself while it has nothing to show and leaves no gap (unless `show` has `empty`); in the dashboard editor it shows a *Notification Center* placeholder instead.

| Option | Description |
| --- | --- |
| `categories` | Only these categories (their ids). Default: all. |
| `max_cards` | At most this many notifications; an "N more" row opens the Notification Center. Default: all. |
| `ignore_audience` | Also show the notifications meant for other people (what the Dashboard shows anyone now). Default: `false`, only the notifications the Dashboard shows the logged in user's person now. |
| `show` | What the card shows (the editor's *Show*): `active` (the active notifications), `upcoming` (Upcoming under them, as on the Overview: what shows later today and the notifications snoozed until a time today) and `empty` (*All done* instead of hiding the card). Default: `[active]`. The older `show_empty: true` reads as `[active, empty]`. |

```yaml
type: custom:notification-center
categories: [emergency, chores]
max_cards: 3
```

## The Notification dashboard card

The dashboard card that shows one notification on a dashboard, in the look of the tile and alert cards: an icon, a label with a short data after it, the message, an optional second line (Info), and buttons on the right. The card colour is used for the border, the icon, the label and the buttons; the background is the normal card background.

**With a Notification Center notification:** choose its sensor (`sensor.nc_<name>`) as the entity, and everything comes from the Notification Center: name, icon, colour, message and Info. Every active notification of the notification shows (a notification started by its entities can have several), with all its buttons and its tap (see [Buttons](#buttons)). A Snooze with more than one time offers them on the notification. The Channels do not count: the card was placed for this notification. Snoozed, it shows greyed with *Snoozed until …*; waiting greyed with the line of Upcoming (*Shows when …*); upcoming (due later today) or scheduled (its next occurrence) as in Upcoming, with its *Done* and *Dismiss* buttons; done today without buttons; idle greyed, with *No active notification* and when it was last done. Two options, in the dashboard card editor:

| Option | Description |
| --- | --- |
| `show_when` | *Show when the notification is*: `active`, `waiting`, `snoozed`, `upcoming`, `scheduled`, `done` (*Done today*), `idle`. Left out: always shown. In the dashboard editor a card hidden now shows faded, with a line that says so. |
| `ignore_audience` | *Ignore audience* (default `true`): everyone sees it. `false`: only the notification's Audience, in their person state now. |

```yaml
type: custom:notification-center-card
entity: sensor.nc_washing_machine
show_when: [active, snoozed]
```

**On its own:** with any other entity (or none), the dashboard card shows what its options say; when it shows is up to its Visibility tab. All options are in the dashboard card editor:

| Option | Description |
| --- | --- |
| `entity` | Gives the default label (the device or entity name), the icon, and the data. |
| `label`, `message`, `info` | Text. A template (`{{ … }}`) and the placeholders `{Floor}`, `{Area}`, `{Device}`, `{Entity}` and `{State}` of the entity work too. |
| `icon` | Default: the entity's icon. |
| `color` | A colour name of the colour picker (`red`, `teal`, …), a CSS colour (`#ff9800`) or RGB (`[255, 152, 0]`). Default: the primary colour. |
| `highlight` | `none` (default), `pulse`, `glow`, or `alert` (the background pulses like the alert card). With reduced motion it stays still. |
| `data` | The data after the label. `type`: `state`, `attribute` (with `attribute`), `last_changed`, `last_updated` or `custom` (with `custom`, a text or template). For a time, `time_format`: `relative` (default), `duration`, `time`, `date` or `datetime`. A time within five minutes of the last restart is left out. |
| `tap_action` | A Home Assistant action for a tap on the card. Default: nothing. |
| `buttons` | A list of buttons, each with `icon`, `label` (the tooltip) and `tap_action`. Default: none. |

```yaml
type: custom:notification-center-card
entity: binary_sensor.dishwasher_leak
label: Water leak
message: Water leak at the {Device}!
icon: mdi:dishwasher
color: red
highlight: glow
data:
  type: last_changed
buttons:
  - icon: mdi:volume-off
    label: Mute
    tap_action:
      action: perform-action
      perform_action: switch.toggle
      target:
        entity_id: switch.dishwasher_leak_mute
visibility:
  - condition: state
    entity: binary_sensor.dishwasher_leak
    state: "on"
```

## The Notification badge

The small twin of the Notification dashboard card, for one entity, at the top of a sections view (*Add badge*, then *Notification*). Its options are those of Home Assistant's entity badge, with its own elements: **Entity**; under *Content* **Name**, **Color**, **Icon**, *Displayed elements* (name, state, icon) and **State content**; under *Interactions* the tap, hold and double tap actions.

**With a Notification Center notification:** everything comes from the notification: its icon, its colour by status (active the notification's colour, snoozed orange, upcoming and scheduled purple, done green, the rest grey, as the sensor's `icon_color`; the status in the sensor's order: active, waiting, snoozed, upcoming, done, scheduled, idle), its message and its highlight (the icon pulses and the border takes the colour while it is active). *State content* picks one or more of *Message* (default), *Info line*, *Data* (the step's Data, as after the label of the notification), *Status* (*Active*, *Waiting*, *Snoozed until 18:00*, *Shows today at 19:00*, *Scheduled Tue 10:00*, *Done today*, *Idle*), *State since* (when the sensor's state last changed, *5 minutes ago*) and *Name*; with several open notifications (Notification entities) the first one's message shows, with *+N*. *Name*, *Icon* and *Color* change the notification's (the colour only while active). A tap runs the notification's Tap behavior, unless the badge sets its own tap action; hold and double tap work as on Home Assistant's badges. The Channels do not count. Under *Notification*: `show_when` and `ignore_audience`, as on the dashboard card (default: always shown, everyone sees it).

```yaml
type: custom:notification-center-badge
entity: sensor.nc_cat_at_home
state_content: [message, status]
show_when: [active, snoozed]
```

**With another entity:** it is Home Assistant's entity badge, with the same options; when it shows is up to its Visibility tab.

After an update the card follows the new version once Home Assistant is restarted and the browser page is reloaded.

## Development

The integration is in `custom_components/notification_center`. The Overview and the dashboard cards are TypeScript and Lit, in `frontend/`.

```bash
# Frontend: install, check and build into custom_components/notification_center/frontend/
cd frontend
npm ci
npm run lint
npm run typecheck
npm run build

# Python 3.14: lint, type check and test (build the frontend first)
uv venv -p 3.14 && source .venv/bin/activate
uv pip install -r requirements_test.txt
ruff check . && ruff format --check .
mypy custom_components tests
pytest
```

Every version number (manifest, `pyproject.toml`, `frontend/package.json`, `frontend/src/shared/version.ts`) must match; `python scripts/check_version.py` checks this, and the release workflow also compares it with the tag.

To release, run the *Release* workflow from the Actions tab with the version (for example `0.0.1`). It checks the versions, builds the frontend, and creates the tag and the GitHub release with `notification_center.zip` and the matching changelog section. A release published by hand also gets the zip attached.
Ideas deferred to after 1.0 are collected in [BACKLOG.md](BACKLOG.md).

## License

MIT, see [LICENSE](LICENSE).
