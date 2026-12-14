# Settings search coverage

This document records what a client-side search bar over the Settings dialog can and
cannot find in the bundled plugin panes and the core panes, and what markup a plugin
author should use so their settings are findable. It describes changes; it does not
apply them, and it changes no plugin API.

The indexer reads the rendered DOM inside `#settings_dialog_content`. All panes are
rendered at once when the dialog opens, so a pane does not have to be the active tab to
be indexed. Content that an `if:` binding removed is absent; content that is merely
hidden with `visible:` or a `.hide` class is still in the DOM and is indexed. Nested
editor dialogs (`.modal` elements other than the Settings dialog itself) are excluded.

## How the indexer sees a settings pane

- **Searchable units** are one entry per `.control-group`, plus every `h3`, `h4`, `h5`
  and `legend` inside a pane, plus every bare `label` that is not inside a
  `.control-group`.
- **Title of a control group** is the text of its `.control-label`; failing that, the
  text of its first `label` (the checkbox or radio caption); failing that, the text of a
  `legend` or heading inside the group.
- **Help text** is the concatenated text of the `.help-block` elements inside the group.
  A `help-block` nested inside a `label` is removed from the label title before it is
  indexed, so it does not run into the title. A hit that only occurs in help text still
  returns the row, but a hit that only occurs in a `.help-inline`, a `title` attribute, a
  `placeholder` or an `<option>` does not.
- **Sub-options are not separate entries.** In a group with one `.control-label` and
  several `label.checkbox` / `label.radio` children, only the group title and the
  `.help-block` text are indexed, not the caption of each option.
- **Result strings are bounded.** Matching uses the full flattened title, breadcrumb and
  help text. The displayed title, breadcrumb and help snippet are capped at 100
  characters and end with `...` when shortened. Text extraction for display also stops at
  the first block/newline or font change (`code`, emphasis, strong, badges and labels),
  appending `...` instead of showing the text after it.
- **Table rows and list items are not indexed** as their own entries, so the installed
  plugin list, the user and group tables and the backup list cannot flood results. A bare
  `label` inside a `table` or `li` is skipped for the same reason.
- **Nested editor dialogs are excluded.** The user, group, profile and plugin editors are
  `.modal` elements rendered inside a pane; their control groups are not settings of that
  pane, so only the Settings dialog itself is searched.
- **Breadcrumb** is the top-level tab label from `#settingsTabs` plus the labels of
  nested `nav-pills` / `nav-tabs` whose `.tab-pane` is an ancestor of the row.
- **Conditional sections:** an `if:` / `ifnot:` binding removes markup from the DOM and
  makes it unfindable until the condition is true. A `visible:` binding or a `.hide`
  class keeps the markup in the DOM, so the rows are found even while collapsed; the jump
  then scrolls to the nearest visible ancestor.
- **Free-form panes** without labels, headings or control groups produce no entries at
  all, so only their breadcrumb is known and nothing in them is findable.

## Bundled plugin settings templates

Every `*_settings.jinja2` under `src/octoprint/plugins/*/templates/` is listed. Line
numbers are from the file as it stands.

| Plugin | Template path | Markup pattern used | What search cannot find there | Concrete markup change that would make it searchable |
| --- | --- | --- | --- | --- |
| Achievements & Instance Stats | `src/octoprint/plugins/achievements/templates/achievements_settings.jinja2` | Heading + control groups. `h3`/`h4` at 1, 18, 40, 42; one labelled group at 4-15; three button-only groups at 21-29, 30-37, 45-52; help text in `help-inline` (13, 27). | The three reset buttons: their groups have no `.control-label`, no `label` and no heading, so the groups are skipped (the button caption is not read). Text only in `help-inline` is not help text. | Nothing that keeps the layout: a `.control-label` beside a button would duplicate the caption in the left column. The `h4` headings are the searchable anchor. |
| Action Command Notification (tab: Printer Notifications) | `src/octoprint/plugins/action_command_notification/templates/action_command_notification_settings.jinja2` | Control groups at 4, 13, 23. Two checkbox groups titled by their `label` (6, 15), one group with `.control-label` + textarea (24-29). `help-block` at 19 sits *inside* the label; `help-inline` at 30. | Nothing is unreachable: the `help-block` at 19 is stripped from the label title and read as help text, so the row is both found and readable. The regex tutorial (30) is `help-inline` and is not help text. | None. |
| Printer Dialogs (plugin: Action Command Prompt) | `src/octoprint/plugins/action_command_prompt/templates/action_command_prompt_settings.jinja2` | `h3` at 1; labelled group with three radio labels at 4-29; "Advanced options" block at 30-67 in `.hide`, with two labelled/short groups (37, 48, 57). | The three radio captions (12, 19, 26) are not separate entries; the advanced block is indexed while collapsed, so a jump there highlights the block's visible ancestor, not the hidden row. | None needed; the advanced block is already conventional. If the captions must be findable, put their distinguishing text in a `.help-block`, which changes the layout. |
| Announcements | `src/octoprint/plugins/announcements/templates/announcements_settings.jinja2` | Heading only: `h3` at 1, then a `table` (3-27) with one `tr` per channel, pagination (28-45) and a refresh button (47-49). | Every channel row (name, description, URL, enable toggle) and the refresh button. | None that preserves the table: a heading or control group per row would restyle it. Per-channel entries need an indexer hook on the name cell, not markup. |
| Application Keys | `src/octoprint/plugins/appkeys/templates/appkeys_settings.jinja2` | `h3` at 1 and 102; hidden bulk toolbar at 6-48; keys table at 49-82; labelled form at 104-125. | Individual keys (user, application identifier), the revoke/details actions, and "Revoke selected" (44-47), which is outside any control group. | None neutral. The manual-generation form is the only findable part, which is consistent with keeping large tables out of results. |
| Backup & Restore | `src/octoprint/plugins/backup/templates/backup_settings.jinja2` | `h3` at 26, 148, 189; backup table at 59-106; checkbox groups at 153-162, 164-172; button-only group at 174-185; upload snippet; configuration modal at 221-272. | The backup list rows, and the "Create backup now" row (174-185), which has no label. The restore block (188-195) exists only while `restoreSupported()`. | Add a `.control-label` to 174? It would add a caption column next to the button. The `h3` "Create backup" is the anchor; leave the table by design. |
| Classic Webcam | `src/octoprint/plugins/classicwebcam/templates/classicwebcam_settings.jinja2` | `h3` at 2 and 22, then included snippet control groups (4-6, 25, 34-36); advanced options in `.hide` (14-18, 33-38). | Advanced rows are indexed while collapsed, but the jump highlights their visible ancestor. All stream and snapshot fields are labelled in their snippets. | None; this is the reference pattern for a plugin pane. |
| Custom Control Manager | `src/octoprint/plugins/customcontrolmanager/templates/customcontrolmanager_settings.jinja2` | `h3` at 1, then a Knockout template list (8), two "Add" buttons (11-18) and script templates (21-92). The editor is a `.modal hide` (95-363). | Everything the user defined: control and container names are rendered from the templates, and the container title is an `h1` (28), which is not one of the indexed heading levels. The editor fields are excluded as a nested modal. | Nothing neutral at pane level. Indexing `h1`/`h2` or the rendered `.custom-control` labels (63, 73) would have to happen in the indexer. |
| Error Tracking | `src/octoprint/plugins/errortracking/templates/errortracking_settings.jinja2` | `h3` at 1, labelled group at 29-38, checkbox group with `help-block` at 19-28, prose paragraphs at 3-16 and 41-52. | Nothing among the settings; the explanatory paragraphs are not indexed. | None needed. |
| Event Manager | `src/octoprint/plugins/eventmanager/templates/eventmanager_settings.jinja2` | No heading and no control group in the pane. An `alert` (1-5), a column header row (6-13), one `row-fluid` per subscription (14-37), an Add button (38-44). Control groups exist only in the `.modal hide` editor (49-137). | The whole pane: it yields zero entries, so no subscription, the "Add" button and the event list are all unfindable. | Add `control-group` to the row div at 16 and `control-label` to the name column at 17. Neither class is styled outside `.form-horizontal`, so the pane is unchanged; each row gains a title. See the before/after below. |
| GCode Viewer | `src/octoprint/plugins/gcodeviewer/templates/gcodeviewer_settings.jinja2` | `h3` at 1, labelled groups at 3-16, 17-38, 46-56, `fieldset`/`legend` at 39-40, a second unlabelled `.controls` at 27-32, `ifnot:` block at 57-71. | The mobile size threshold input (28-30) has no label of its own; the conditional compression group is only indexed while compression is off. | None neutral; give the mobile input its own `.control-group` only if a layout change is acceptable. |
| Healthchecks | `src/octoprint/plugins/health_check/templates/health_check_settings.jinja2` | `h3` at 1; two checkbox groups (4-13, 14-23) with `help-inline` (11, 21). | Nothing among the settings, but the explanations are `help-inline` and are not help text, so a hit that only exists there fails. | Rewriting 11 and 21 as `.help-block` adds block spacing and moves the sentence under the checkbox; do not do it for search alone. |
| Logging | `src/octoprint/plugins/logging/templates/logging_settings.jinja2` | `h3` at 1 and 101; log file table at 52-81; two `h5` column headers at 106, 109; one `row-fluid` per logger (112-134) and an add row (135-151) inside a `form-horizontal` (102). | Log file names; every configured logger row, whose component name is a bare `<span>` (115) and whose select has no label. | None neutral: a `.control-label` inside `.form-horizontal` floats a 160 px column and reflows each row. The `h5` headers are the only anchor. |
| Plugin Manager | `src/octoprint/plugins/pluginmanager/templates/pluginmanager_settings.jinja2` | `nav-pills` at 57-67, three tab panes, `h3` at 142, 308, 352, tables at 208, 312, 374, toolbar with an unlabelled search input (145-149), configuration modals at 511 and 792. | Plugin names, orphan data and timing rows, and the toolbar's filter buttons, which carry only `title`/`aria-label`. Modal configuration is excluded. | None needed: the tables are excluded by design, and adding labels to the toolbar would change it. |
| Serial Connection | `src/octoprint/plugins/serial_connector/templates/serial_connector_settings.jinja2` | `nav-pills` at 6-19, four tab panes, 13 `fieldset`/`legend` pairs, labelled groups throughout, several bare `.controls` checkbox blocks inside fieldsets (836-844, 850-857, 894-902, 906-914, 918-935, 939-947), advanced blocks in `.hide` (132-144, 357-419, 567-701, 782-831). | Individual radio captions ("Always", "Never", "When printing") and the firmware checkboxes inside one group are not separate entries; the fieldset-level checkbox rows are found by their caption, because a nested `help-block` is stripped from the title. | Largely none needed; this is the best-covered pane. Splitting each caption into a group would reflow the radio lists. |
| Software Update | `src/octoprint/plugins/softwareupdate/templates/softwareupdate_settings.jinja2` | `nav-pills` at 89-96, two tab panes, `h3` at 152 and 219, version and log tables (155-205, 222-237), an inline release-channel select (186-188), configuration modal at 244-301. | Every update row, the per-entry release channel selector, and the excluded modal settings. | None that keeps the table: the `h3` headings are the anchors. A `label` around the "Release Channel" span would restyle the cell. |
| Software Update (wizard) | `src/octoprint/plugins/softwareupdate/templates/softwareupdate_wizard_settings.jinja2` | `h3` at 1, prose at 3-9 and 17-23, three included control groups (12-14). | Everything: `get_template_configs` registers it as a `wizard` template (`src/octoprint/plugins/softwareupdate/__init__.py` 1680-1688), so it is never inside `#settings_dialog_content` and is not part of the Settings dialog at all. | None; out of scope for the settings indexer. It is conventional markup if it is ever reused in a pane. |
| Anonymous Usage Tracking | `src/octoprint/plugins/tracking/templates/tracking_settings.jinja2` | `h3` at 1, checkbox group (6-14), labelled Instance ID group (15-24), one group with 13 checkbox options (25-94). | The individual tracked events (`pong`, `startup`, `printer`, …) — they are option captions inside a single group, not separate entries. | None neutral; each event would need its own group, which is a layout rewrite. The group title "Tracked events" is what is found. |
| Virtual Printer | `src/octoprint/plugins/virtual_printer/templates/virtual_printer_settings.jinja2` | `h3` at 1 and one checkbox group with `help-block` (4-13). | Nothing. | None needed. Note the untranslated `h3` at 1, which is a separate i18n issue. |

**Headline.** Coverage is limited by markup shape, not by plugin count. `eventmanager` is
the only pane with no indexable entry at all: it has no heading and no control group, and
its subscription rows are plain `row-fluid` divs. `customcontrolmanager`, `announcements`,
`logging`, `pluginmanager`, `softwareupdate`, `appkeys` and `backup` are table- or
button-driven: their headings and the few conventional groups around the tables are what
is findable, which is the intended trade-off for large lists — except in
`customcontrolmanager` and `announcements`, where the list is the setting. `achievements` has three untitled button rows. `tracking`,
`serial_connector` and `action_command_prompt` follow the convention but fold their
option captions into a single group title, so the individual options are not entries.
`classicwebcam`, `virtual_printer`, `gcodeviewer`, `errortracking`, `health_check` and
`action_command_notification` need no markup change at all.

## Core settings templates

| Pane | Coverage | Gaps |
| --- | --- | --- |
| `dialogs/settings/accesscontrol.jinja2` + `snippets/settings/accesscontrol/*` | `h3`, two tab panes; user and group editors are conventional forms (control groups at `users.jinja2` 105-151, `groups.jinja2` 98-127). | The user table (`users.jinja2` 1-46) and group table (`groups.jinja2` 1-47) are not indexed; permission and subgroup lists are tables inside the editors (`permission_list.jinja2` 3-21). |
| `dialogs/settings/api.jinja2` | `h3` at 3 and one labelled checkbox group (4-14). | None. |
| `dialogs/settings/appearance.jinja2` | Full control groups (3-95, 186-242, 246-277), `h4`/`h5` at 182, 184, 244. | The language pack modal (98-180) is excluded. |
| `dialogs/settings/features.jinja2` | Control groups throughout; conditional group at 73-97. | None; option captions inside groups are not separate entries, as everywhere. |
| `dialogs/settings/folders.jinja2` | Labelled groups (4-52, 53-62), two `h3` (2, 78), disk thresholds (82-101). | None. |
| `dialogs/settings/gcodescripts.jinja2` | Nine labelled groups, one per script. | Help text is `<small>` (9, 18, 28, 39, 48, 57, 66, 83), not `.help-block`, so a hit that only exists there fails. |
| `dialogs/settings/printerconnection.jinja2` | `h3`/`h4` at 1, 3 and one autoconnect checkbox group (32-40). | The defaults are a `<dl>`/`<dt>` block (11-22): neither "Connection Type" nor the parameter values are entries. |
| `dialogs/settings/printerprofiles.jinja2` | `h3` at 1 and an "Add Profile" button. | The profile table (`snippets/settings/printerprofiles/profiles.jinja2` 1-33) is not indexed; the editor is a `.modal hide` (`profileEditor.jinja2` 1) whose tab panes and `h3`s are excluded. |
| `dialogs/settings/server.jinja2` | Six `h3` sections with included control groups (1, 5, 17, 22, 27, 31; includes at 3, 13-15, 20, 25, 29, 33). | Paragraph-only includes carry no entries; the connectivity block is wrapped in `visible:` (`serverOnlineCheck.jinja2` 3) and the blocklist URL/TTL sit in `.hide` (`serverPluginBlocklist.jinja2` 10-13). |
| `dialogs/settings/temperatures.jinja2` | `h3` at 2, 17, 42; control groups at 3-16, 18-26, 27-41. | Preset rows are `row-fluid` divs with unlabelled inputs (51-78); only the `h4` "Extruder"/"Bed" headers are found. |
| `dialogs/settings/terminalfilters.jinja2` | `h3` at 1 and two `h4` column headers (5, 8). | Filter rows (13-30) have no labels; the add/reset buttons carry only `title`. |
| `dialogs/settings/webcam.jinja2` | Three `h3` sections, included control groups, advanced block in `.hide` (40-45). | Advanced rows are indexed while collapsed; the jump highlights their visible ancestor. |

The core panes follow the same convention as the well-behaved plugins, so the same three
gaps recur: table-driven lists (`users`, `groups`, `profiles`, `temperatures`,
`terminalfilters`), help text written as `<small>` or `help-inline`, and definition lists
(`printerconnection.jinja2` 11-22).

## Inconsistent plugins: before/after snippets

### Event Manager: give each row a title (appearance-neutral)

`src/octoprint/plugins/eventmanager/templates/eventmanager_settings.jinja2` 14-22. The
pane is not a `.form-horizontal`, and Bootstrap 2 only styles `.control-group` and
`.control-label` beneath `.form-horizontal`, so adding both classes changes no pixels:

```html
<!-- before -->
<div class="row-fluid">
    <div class="span4">
        <span style="display: inline-block; width: 20px; text-align: center">…</span>
        <span data-bind="text: name() ? name() : command(), attr: {title: command}"></span>
```

```html
<!-- after -->
<div class="row-fluid control-group">
    <div class="span4 control-label">
        <span style="display: inline-block; width: 20px; text-align: center">…</span>
        <span data-bind="text: name() ? name() : command(), attr: {title: command}"></span>
```

Each subscription becomes one entry titled with its name. The badge at 23-25 is inside
that column, so it ends up in the title; move the badge out of the `.span4` if that text
is unwanted.

### Achievements: the reset rows cannot be fixed in markup

`achievements_settings.jinja2` 21-29. The group contains only `.controls` and a button, so
there is no text the indexer may use as a title:

```html
<div class="control-group">
    <div class="controls">
        <button class="btn btn-warning" …>Reset time based achievements</button>
```

Adding `<label class="control-label">Reset time based achievements</label>` inside the
`form-horizontal` at 20 duplicates the button caption in a 160 px left column and reflows
the row. Do not do it; the `h4` "Reset achievements" at 18 is the searchable anchor.

### Logging: a logger row cannot become a control group

`logging_settings.jinja2` 112-126. The rows live inside `form-horizontal` (102), so a
`.control-label` would float left and push every select out of its column:

```html
<div class="row-fluid" style="margin-bottom: 5px">
    <div class="span8"><span data-bind="text: component"></span></div>
    <div class="span3"><select class="input-medium" …></select></div>
```

The change would alter the layout of every row, so it is not recommended. The `h5`
"Name"/"Level" headers at 106 and 109 are what search finds.

### Healthchecks: `help-inline` is not help text, but swapping it is a visual change

`health_check_settings.jinja2` 6-12:

```html
<label class="checkbox">… {{ _("Ignore Hints") }}</label>
<span class="help-inline">{{ _("If you don't want to get hints …") }}</span>
```

`help-block` is a block with its own margins, so replacing line 11 (and 21) moves the
sentence below the checkbox and adds spacing. Do not change it for search; if the text
must be findable, the indexer would have to read `.help-inline` as help text, which is an
indexer change and also affects many core panes.

### Custom Control Manager: the rendered container title is an `h1`

`customcontrolmanager_settings.jinja2` 26-31 renders user-defined container titles as
`<h1>`:

```html
<h1 data-bind="toggleContent: { … }"><i class="fas" …></i>
    <span data-bind="text: name"></span></h1>
```

`h1` is not in the indexed heading set (`h3`–`h5`, `legend`), so no container is
findable. Changing it to `h5` would shrink the title noticeably; do not. Either add
`h1`/`h2` to the indexer or accept the gap.

## Recommended convention for plugin authors

- Put each setting in its own `.control-group` inside a `.form-horizontal`, with a
  `<label class="control-label" for="…">` and a matching `id`, then a `.controls` block.
  One group per setting, not one group per section.
- Use `<div class="control-group"><div class="controls"><label class="checkbox">…` for a
  lone checkbox or button row so the group gets a title from the label. Give groups that
  contain only a button a `.control-label`; otherwise the row is untitled.
- Write help text as `.help-block` inside the group, not `.help-inline`, `<small>` or a
  `title` attribute: only `.help-block` is indexed, and a hit found only in help text
  still returns the row.
- Use `h3`, `h4`, `h5` and `legend` for section structure. `h1` and `h2` are not indexed,
  and neither is bold text used as a column header.
- Do not expect `title`, `aria-label`, `placeholder` or `<option>` text to be findable.
  Option captions inside a group are not entries either, so state the distinguishing
  detail of an option in the group's `.help-block` when it matters.
- Keep large tables as tables. They are excluded on purpose; give the section a heading
  so it can be found, and do not add a control group per row.
- Rows hidden with `.hide` or `visible:` are still indexed, so "Advanced options" content
  is findable while collapsed. Markup removed by an `if:` binding is not indexed until its
  condition is true, and editor dialogs are excluded, so do not put the only route to a
  setting behind `if:` or inside a modal.
- This is a markup convention only. `get_template_configs`, the template config keys, the
  mixins and every other plugin API stay exactly as they are; a plugin that follows none
  of this still loads and runs.

## Out of scope

- **Third-party plugins are not audited here.** Plugins outside this repository, including
  those installed into the basedir `plugins` folder or from the plugin repository, are not
  in the tree and cannot be checked. The convention above is what their authors should
  follow, but nothing enforces it and no API changes to help them.
- **No templates are changed by this document.** It records what the indexer finds and
  what a change would look like; the changes themselves are separate work, and the
  before/after snippets above are marked where they would alter appearance.
- The indexer implementation itself is not reviewed here, only the markup it reads. The
  behaviour of the visibility filter, of the heading set and of the help-text rule is
  taken as given and noted as an assumption where it decides a row.
