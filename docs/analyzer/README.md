# Analyzer Documentation

This folder is the canonical home for MF4 Data Analyzer product and feature
documentation.

## Routing

| Area | Path | Use for |
| --- | --- | --- |
| Maintenance | [维护导航](maintenance.md) | Trace a user action to its code, state owner, failure feedback, focused tests and Windows build references. |
| Acquisition | `docs/analyzer/acquisition/` | CAN/XCP/data-acquisition feasibility reports, P0/P1 plans, runbooks, hardware notes, and acquisition-specific reviews. |
| User guide | `docs/analyzer/user-guide/` | Published user-facing guide files and rendered QA artifacts. |
| UI prototypes | `docs/analyzer/ui-prototypes/` | HTML mockups, visual references, screenshots, and interaction option demos. |
| Reviews | `docs/analyzer/reviews/` | Analyzer code reviews, re-reviews, execution reports, and follow-up audit artifacts. |
| Plans | `docs/analyzer/plans/` | Feature/execution plans for analyzer work (acquisition plans stay in their own area). |
| Specs | `docs/analyzer/specs/` | Feature design specs and technical decision records. |
| Diagnostics | `docs/analyzer/diagnostics.md` | Runtime log locations, retention, environment overrides, and support collection. |

Published guide entry points:

- Analyzer guide: `docs/analyzer/user-guide/user-guide.html`
- Acquisition Cockpit guide: `docs/analyzer/user-guide/acquisition-cockpit-guide.html`
- TraceLab 7.7 release notes (archive): `docs/analyzer/user-guide/tracelab-v7.7-release-notes.md`
- TraceLab 7.6 release notes (archive): `docs/analyzer/user-guide/tracelab-v7.6-release-notes.md`

## Current Product Baseline

The current baseline is TraceLab 8.7.4. Manual chart bounds take effect on
Enter or focus loss. Order analysis and Batch use the RPM factor to convert
speed channels, including mm/s and deg/s. Time-domain Views support two-point
alignment, and projects that save this alignment use format v11. The View
template menu lets you choose a template for newly opened files.

In 8.7.3, time-domain View templates gained the ability to store
axis settings, filters and layout alongside channels. You can preview a
template, compare it with the current View and undo its application. Chart
copies and exports redraw curves at the output resolution by default.

In 8.7.2, UltraView gained the ability to fill missing previews when
Views are placed, replaced or rebound. Board text scales with the canvas, and
the Layout panel switches between free placement and templates. Interactive
and batch order analysis use the time span shared by the signal and speed
channel without extrapolating speed.

8.7.1 added an overview strip under the time range in all five analysis
sections. Drag the selection to move it or drag either edge to resize it.
Tables that automatic detection cannot read can be opened by choosing the
sheet, header, unit and time column. Projects that use such a layout are
written as format v10. Compute and plot buttons stay fixed at the bottom of the
Inspector, and curves break across long invalid stretches instead of drawing a
slope.

8.7.0 added a resident reader process that opens several files in a row, which
speeds up small files, multi-file drops and project restore. An MF4 that
exceeds the memory budget can be reloaded with each channel's own time base.
Analysis parameters are stored in the View as they are edited, and Order and
FFT-vs-Time panes with different sample rates are each computed at their own
rate. Windows Lite no longer imports audio or video files and no longer ships
`av.7z`; use the Full package for those.

8.6.8 raised the default to 24 Views in TimeDomain and in each of the four
analysis sections. Users can set the number of rows per screen in split time
charts and click a highlighted reading to pin it in time and FFT charts. The FFT
preview updates the selected time range on pan and zoom.

8.6.5 added one View per selected signal in FFT-vs-Time and Order and support
for overlaying several FRF outputs of one input in a single pane. It also
improved View switching and fixed lost or misplaced View state on project save.

8.6.1 numbered the recorded sources of a multi-source MF4 in the channel list,
showed the full signal name and source on hover, and let channel search match
the source.

8.6.0 added time shifts for derived channels,
continuous scrolling in split time-domain charts, and more responsive chart
navigation and file-import handoff on Windows. The Lite split-media builder can
use the Windows archive library to create its 7z archives.

8.5.2 added runtime switching between the light and Graphite themes, a DBC
choice dialog with multi-DBC decoding for CAN
logs, faster and leaner opening of large ASC and BLF logs, one grouped
import-notice card, an FFT-vs-Time memory budget with actionable limits, and a
Windows Lite delivery that can ship media support as a separate `av.7z`.
8.5.1 made opening ordinary measurement files and CAN logs faster. It retains the 7.6 ASCII (`.asc`),
NI TDMS (`.tdms`), and the original 12-View expansion, as well as the native WinWert
(`.wwt`), ZFGE2/TestRunPRO (`.zfd`), and MATLAB (`.mat`) imports introduced
in 7.7.
7.8 added a draft-based channel configuration manager with View matching
preview, JSON import/export, and keep/replace/skip conflict handling. Separate
full and Analyzer-only Windows packages remain available. 7.9 makes precision-
touchpad Ctrl/Shift zoom symmetric across analysis views, restores bidirectional
Y-axis scaling in overlay mode, and tightens dense-plot interaction budgets.
7.9.1 refines batch input and image-export workflows, and resolves time-domain
custom X axes independently per source while preserving source-level failure
diagnostics. 7.9.2 fits the batch panel and its preview window to the available
screen so the footer actions stay reachable on a laptop, tightens the panel's
two header rows, and ranks the batch action buttons through the global
primary/accent/destructive roles. 7.9.2 also adds optional slice export to
Batch FFT-vs-Time and Order-vs-Time: one fixed-time or fixed-frequency/order
dimension with up to four overlaid positions, an extra chart row on the
exported PNG, and a compact slice workbook that replaces the full long-format
data file when the toggle is on (off leaves both byte-identical to before);
the same pass also fixes time-domain chart-statistics extrema markers to
render at their intended on-canvas size. 7.9.3 pairs a uniquely named RPM
signal from another batch source with the selected order-analysis signal, so
multi-rate inputs can be aligned on time instead of failing source lookup.
Its batch heatmap exports also add a translucent red highlight band behind each
slice marker while preserving the curve-matched centre line. 7.9.4 moves the
COT order spectrogram's supporting points onto an evenly spaced *time* grid
(ArtemiS Step Size semantics) instead of hopping through the angle domain, so
frame centres land on multiples of the requested time resolution and a batch
slice at t=10 s hits 10.000 s exactly; the reported coverage now spans only the
analysed range, so the time axis no longer implies data outside it. The batch
representative-image preview also surfaces the renderer's slice clamp/merge
warnings instead of dropping them. 7.9.5 recovers complete HEAD HDF channel
names from the file's extended-name field, shows their full text in channel-tree
tooltips while middle-eliding long rows, and limits analysis signal pickers and
the time-domain X viewport to sources attached to the current View. TimeDomain
rendering now uses measured on-screen ink to govern envelope downsampling,
anti-aliasing, and raster-cache admission, with a frame-time fallback for
unexpected expensive paints. The Cocoa acceptance gate passed; Windows ink
threshold recalibration remains a separate release gate. The same release also
repairs the covered right corners of combo boxes and standardises them at 7 px.
7.9.6 adds single-analysis and Batch FRF system identification with explicit
input/output pairing, H1/H2 transfer estimates, magnitude/phase/coherence
panels, and CSV/PNG/manifest output. 7.9.7 then unifies the analysis and Batch
control surfaces, simplifies parameters that did not alter the default
calculation, and completes FRF's shared frequency interactions: linked
single/dual cursor readouts, physical-Hz log ticks, and the same point-markup
and clear controls as TimeDomain. Current-View file removal is also available
while analysis modes are active. 7.9.8 gives every analysis View its own
attached-file scope — new Views start empty, switching restores each View's own
scope, and copying a View is what inherits the full configuration — and
upgrades the file-pane link button into a composable file-scope follow menu:
attach new loads to the active context, inherit file scope on newly created
Views, and fill an empty analysis View from the TimeDomain focus on mode entry.
With attach-on-load enabled, loading while an analysis section is active now
attaches to that section's active View instead of the background TimeDomain
View. Batch sheets accept drag-and-drop file intake and reuse the main-window
BLF+DBC pairing dialogs for disk imports. 8.0 adds UltraView as a read-only,
multi-Board comparison workspace for existing Time, FFT, FFT-vs-Time, FRF,
and Order Views. It supports template and 12-column free-grid layouts, direct
card manipulation, canvas zoom/pan/minimap navigation, per-Board undo/redo,
project persistence, and PNG export without recomputing or mutating source
Views. Project saves use atomic replacement, and large BLF/ASC imports avoid
eagerly materializing one dense shared table. (8.0 also recomputed restored
analysis Views across inactive tabs; that has since been retired: opening a
project, switching tabs or focus, and opening UltraView compute nothing --
restored analysis Views show their settings as pending until the user clicks
compute.)
8.0.1 refines UltraView exports to fit their populated free-grid content,
centres fit cards vertically while preserving the captured preview ratio, and
uses right-drag for canvas panning while left-drag continues to box-select. In
the Time workspace, channels can be dragged into the current View or its X band,
and the left-side file/channel order now determines both subplot and overlay
ordering.
8.1.0 synchronized the application title, published guides, and Windows
Full/Analyzer package defaults. 8.2.0 closes the focused View ownership path
for WinWert record visibility and the UltraView release lifecycle: record eyes
only affect the focused Time View, while card-release completion remains safe
during synchronous projection refresh. Smart Layout, Compact Arrange, Card Fit,
and Board Fit remain separate actions with persisted layout intent.
8.2.1 adds configurable cursor-result detail, keeps View management reachable
in narrow windows with safer close behavior, and aligns standard desktop
shortcuts, layered Escape handling, and unsaved-project prompts. WinWert
windows now open as ordinary Time Views without creating a Board, while
per-source custom-X ownership and restored ranges remain explicit.
8.2.2 repairs custom-X branch cursor deltas, shared-axis member rendering and
per-curve legend colors, and stabilizes bottom-axis space and mode-rebuild presentation.
8.2.3 places compact method tabs at the top of Batch, adds next-step guidance,
and unifies header surfaces, stage separators, and button interaction feedback.
Analysis time range follows the current source unless the user edits it; invalid
input is kept for correction instead of silently becoming the full span. Loaded
analysis presets remain the edit baseline, with axis preservation and difference
dots. ZFD long records keep declared sample counts and verified timebases, and
fail closed when the axis cannot be interpreted. Batch disables inapplicable
controls without dropping their values, settles first-show geometry before paint,
and sizes axis tick gutters to the final labels.
8.2.4 adds a file-card action for attaching files to the current View, channel
filter-context restoration, and per-item Batch result details. It corrects
automatic analysis ranges and viewport-following slices, improves spectrum
panning and selection feedback, and aligns cursor readouts across full and mini
modes with channel colors. Progress labels, toolbar branding, and help screenshots
are restored or corrected.
8.2.5 unifies channel-tree disclosure arrows, adds bundled fallback QSS icons,
reduces repeated tree/candidate/facts projection, and adds a 240 ms single-pane
time-View crossfade coordinated with UltraView previews. Other analysis sections
and split panes retain direct restoration. Fractional tick labels keep accurate
precision without changing tick locations or grid divisions.
8.3.0 pins cursor readouts with P, stores shared-axis / filter / color / chart
appearance per View, and writes project files as schema 4 (already the codec
version; older TraceLab builds cannot open these projects). Channels without an
explicit color override now take the default palette by load order, so a missing
file can shift later files' default colors.
8.3.1 vertically centers the pinned-readout identity (`P7`) with the
数值 / 完整 title chrome.
8.3.2 keeps numeric MF4 channels on one shared time axis: duplicate timestamps
keep the last sample, a backward step skips that channel, and range loss,
resampling, and endpoint hold are reported. A channel with no overlap is not
imported as a constant. Single-sample channels merge only when their timestamps
match exactly. A real signal named `t` or `time` stays if it is not a time master.
8.4 adds a DPI-aware startup panel that closes before the main window appears,
refines the sky-blue glass panels with a native Cocoa backdrop and an opaque
fallback, and improves repeat chart transitions and tooltip responsiveness.
8.4.1 keeps a measurement channel named exactly Time from replacing the MF4
public time axis, so the sampling rate stays the file's real time base, while
signals named t or zeit remain selectable. Batch results and Replay report
shared-axis alignment and endpoint fill instead of treating the filled samples
as the original measurement. An FRF range change refreshes the UltraView
preview. The startup panel scales to the current work area, hands over on the
main window's screen, and keeps a reduced-motion preference.
8.4.2 adds cross-View analysis comparison with focus-bound editing and persisted
comparison relations, reversible chart options and one-click restoration. It
improves FRF interaction responsiveness and time-range precision, corrects HEAD
HDF simultaneous sampling to use the header delta (official HEAD Companion
comparison is still pending), and repairs macOS help
opening, the quick-reference panel, and popup teardown.
8.4.4 makes analysis View tabs open their own pages, keeps remembered comparison
indicators visible across navigation, and prevents cross-canvas heatmap dB cache
collisions. Canvas clicks still change only the editing focus.
8.4.5 corrects heatmap automatic windows, comparison edit targets and teardown,
and engineering-coordinate log ranges. It adds explicit FRF pin source-change
status, HEAD HDF encoding and truncation checks, a torque NVH dB reference of
1e-6 Nm with manual and metadata priority, and Windows Lite UNC build fixes.
8.4.6 preserves safely readable import channels with visible diagnostics, keeps
original tabular gaps, and fixes analysis result ownership, FFT-time error
feedback, View presentation and pinned-cursor teardown callbacks.
8.4.7 saves channel-editor derivations and deletions with the project and
replays them from the current source data on reopen. Projects that contain
channel edits are written as schema 5 and need this version or newer; projects
without edits stay schema 4. When one file splits into multiple logical
sources, restore matches sample rate, channel order, and edit recipes by group
identity. If that identity cannot be confirmed, those edits and the saved
sample rate are left unapplied and the user is told.
8.4.8 parses imports in a separate process. A bad MF4 read, a timeout, or an
oversized import leaves the main window up: the import can be cancelled or
retried after extending the time limit, and an import that would exceed the
memory budget is refused before allocation, with a reason. Reopening a project
does not apply saved derivations to a source that cannot be matched, and
closing the image markup editor returns focus to the previous page. UltraView
no longer opens as an unusable miniature window; a minimized tool window can
be restored and returns to its page, and an unfinished drag is cleared when
the window actually deactivates. Shift+wheel scrolls sideways. The resize
cursor appears inside the card edge, and the drag ghost follows the pointer.
Notes, text, shapes, strokes, and connectors can be marquee-selected and moved
together. Image markup starts drawing on press, asks before discarding unsaved
marks on Esc, pans with the pointer, and zooms about the same scene point.
The preview matches the committed mark, and the editor opens at the image size
and is released on close.
8.5.0 adds an opt-in multi-rate MF4 mode (file navigator link menu, off by
default, new opens only): each channel stays on its own sampling clock, zoomed
views draw the real records as points, and the cursor reads per record.
Single-record channels keep their value and are folded under a collapsed
「单点通道」 group. Default MF4 opens keep every raw value on the shared axis
(fastest well-covered channel as reference, nearest-slot placement, per-channel
max/min preserved) instead of interpolating it away; statistics and dual-cursor
intervals use measured points only. In multi-rate mode, channel edits can
combine channels on different clocks over an explicit calculation raster;
projects that use this are written as schema 7. Ordinary opens report progress
on the status bar and reuse an idle reader process; a transient Windows lock on
the progress file no longer aborts an import. Tabular ASC imports verify each
column's name, unit, and values, and refuse ambiguous layouts.
Since 8.6.5, FFT-vs-Time and Order can create one View per selected signal in
one submission (a pristine empty current View may be reused; nothing is created
when capacity is short) or recompute chosen existing Views each with its own
settings, from the View tab's context menu. FRF accepts
one input and several outputs in one pane, computed pair by pair (per-pair
SISO, no multi-input identification) and overlaid with a legend for
visibility and the current output; a known output-unit conflict is refused and
a missing unit needs a one-submission confirmation. Projects with a
multi-output FRF pane are written as schema 9 (older versions refuse them; the
first such save offers to keep the old file by saving a copy).
Update the published guides when these behaviours change; preserve each loader's
timing and unit boundaries instead of describing inferred metadata as measured
truth.

## Acquisition Rule

Acquisition already has its own feature area. Keep related future files there:

- plans: `docs/analyzer/acquisition/plans/`
- runbooks: `docs/analyzer/acquisition/`
- reviews: `docs/analyzer/acquisition/reviews/` if the review is specific to acquisition
- shared analyzer reviews: `docs/analyzer/reviews/`

## Legacy Workflow Docs

Do not move historical `docs/superpowers/` files unless a dedicated migration is
requested. They remain useful as prior implementation records, while new
analyzer-facing artifacts should point to this folder structure.
