// Configuration panel render fn. Driven by Python via
// cef_execute_javascript:
//   setConfigurationPanel({visible:true, tabs, selected_tab, focused, settings});
//   setConfigurationPanel({visible:false});
// Click events fire dauntlessEvent('configuration/<verb>:<arg>').
// Spec: docs/superpowers/specs/2026-06-05-configuration-panel-design.md.

function escapeHtmlCP(s) {
    return String(s)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// For an id interpolated inside a single-quoted onclick="dauntlessEvent('…')"
// argument: JS-escape backslashes and single quotes FIRST, then HTML-escape.
// The attribute value is entity-decoded before the handler is compiled, so
// HTML escaping alone would hand the JS parser a bare quote.
function _cpEventArg(s) {
    return escapeHtmlCP(String(s).replace(/\\/g, '\\\\').replace(/'/g, "\\'"));
}

// Master toggles: one row over several renderer effects. Mirrors
// MASTER_TOGGLES in configuration_panel.py; the two orderings are pinned
// together by test_js_graphics_focusables_match_python.
const CP_MASTERS = [
    ['improved_space',     'Improved Space Visuals'],
    ['realistic_lighting', 'Cinematic Lighting'],
];

// Graphics-tab controls in rendered order: the standalone rows, then the
// masters. Single source for both the focusable list and the rendered rows.
const CP_GRAPHICS_STANDALONE = ['aa_mode', 'dust', 'fullscreen', 'fov'];
// Segmented level selectors right after the masters (Camera Realism:
// Off / Medium / High). Mirrors the order in Python's _focusables().
const CP_GRAPHICS_LEVELS = ['camera_realism'];
// Plain rows that sit INSIDE the Modern VFX group, after the level selectors.
const CP_GRAPHICS_TRAILING = [['camera_shake', 'Camera Shake']];
// Segmented selectors that end the Modern VFX group, after the trailing rows.
const CP_GRAPHICS_GROUP_END = ['bridge_quality'];
// Per-tab "Reset to Defaults" rows. Scoped, not global: the Controls tab
// resets its own bindings, so a fat-finger here can't wipe them.
const CP_RESET_TARGETS = {graphics: 'reset_graphics', gameplay: 'reset_gameplay', audio: 'reset_audio', bridges: 'reset_bridges'};
const CP_GRAPHICS_CTRLS = CP_GRAPHICS_STANDALONE
    .concat(CP_MASTERS.map(m => m[0]))
    .concat(CP_GRAPHICS_LEVELS)
    .concat(CP_GRAPHICS_TRAILING.map(t => t[0]))
    .concat(CP_GRAPHICS_GROUP_END)
    .concat([CP_RESET_TARGETS.graphics]);

// Gameplay-tab controls in rendered order, mirroring CP_GRAPHICS_CTRLS above.
// Hoisted into its own const (rather than pushed inline in _cpFocusableList)
// so a structural test can pin it against Python's _focusables() the same
// way test_js_graphics_focusables_match_python pins CP_GRAPHICS_CTRLS —
// before this, the Gameplay side of the lockstep was only pinned by a
// substring check that could not fail if the list here ever drifted from
// _cpRenderGameplayBody's rendered rows.
const CP_GAMEPLAY_STANDALONE = ['subtitles', 'disable_annoying_dialogue', 'ai_difficulty'];
const CP_GAMEPLAY_CTRLS = CP_GAMEPLAY_STANDALONE
    .concat([CP_RESET_TARGETS.gameplay]);

// Audio-tab sliders in rendered order: [settings key, label]. Mirrors
// AUDIO_VOLUMES in configuration_panel.py (test_js_audio_focusables_match_python
// and test_js_labels_match_python). "UI" is the Interface channel.
const CP_AUDIO_VOLUMES = [
    ['music_volume', 'Music'],
    ['voice_volume', 'Voice'],
    ['sfx_volume',   'SFX'],
    ['ui_volume',    'UI'],
];
const CP_AUDIO_CTRLS = CP_AUDIO_VOLUMES.map(v => v[0])
    .concat(['audio_3d', CP_RESET_TARGETS.audio]);

// One On/Off settings row. `key` names both the setting (`<key>_on`) and the
// action (`toggle:<key>`), so a row cannot read one control and toggle another.
function _cpToggleRow(label, key, on, isFoc) {
    return '<div class="cp-row' + (isFoc(key) ? ' cp-focused' : '') + '">'
         +   '<div class="cp-row__label">' + escapeHtmlCP(label) + '</div>'
         +   '<div class="cp-row__control">'
         +     '<button class="cp-toggle' + (on ? ' cp-toggle--on' : '') + '"'
         +        ' onclick="dauntlessEvent(\'configuration/toggle:' + key + '\')">'
         +       (on ? 'On' : 'Off')
         +     '</button>'
         +   '</div>'
         + '</div>';
}

// One "Reset to Defaults" row, dispatching configuration/reset:<section>.
function _cpResetRow(section, isFocused) {
    return '<hr class="cp-divider">'
         + '<div class="cp-row' + (isFocused ? ' cp-focused' : '') + '">'
         +   '<span class="cp-label">Reset to Defaults</span>'
         +   '<button class="cp-toggle"'
         +      ' onclick="dauntlessEvent(\'configuration/reset:' + section + '\')">Reset</button>'
         + '</div>';
}

function _cpFocusableList(state) {
    // Mirror ConfigurationPanel._focusables on the Python side: tabs
    // first, then per-tab controls. Only Graphics ships in this pass.
    const out = state.tabs.map(t => ({kind: 'tab', target: t.id}));
    if (state.selected_tab === 'graphics') {
        CP_GRAPHICS_CTRLS.forEach(t => out.push({kind: 'ctrl', target: t}));
    } else if (state.selected_tab === 'gameplay') {
        CP_GAMEPLAY_CTRLS.forEach(t => out.push({kind: 'ctrl', target: t}));
    } else if (state.selected_tab === 'audio') {
        CP_AUDIO_CTRLS.forEach(t => out.push({kind: 'ctrl', target: t}));
    } else if (state.selected_tab === 'controls') {
        (state.controls || []).forEach(c => out.push({kind: 'rebind', target: c.id}));
        out.push({kind: 'ctrl', target: 'controls_reset'});
    } else if (state.selected_tab === 'bridges') {
        const b = state.bridges || {pins: [], ships: [], bridges_available: [], adding: false};
        if (b.adding) {
            if (!b.edit_ship) {     // editing: the ship is fixed, no ship rows
                b.ships.forEach(s => out.push({kind: 'bridge_ship', target: s.id}));
            }
            b.bridges_available.forEach(x => out.push({kind: 'bridge_pick', target: x.id}));
            out.push({kind: 'ctrl', target: 'bridge_cancel'});
            out.push({kind: 'ctrl', target: 'bridge_add'});
        } else {
            b.pins.forEach(p => {
                out.push({kind: 'bridge_edit', target: p.ship});
                out.push({kind: 'bridge_remove', target: p.ship});
            });
            out.push({kind: 'ctrl', target: 'bridge_edit_default'});
            out.push({kind: 'ctrl', target: 'bridge_add_open'});
            out.push({kind: 'ctrl', target: 'reset_bridges'});
        }
    }
    return out;
}

function _cpRenderTabstrip(state, focusables) {
    let html = '';
    for (let i = 0; i < state.tabs.length; ++i) {
        const t = state.tabs[i];
        const isActive = t.id === state.selected_tab;
        const isFocused = focusables[state.focused]
            && focusables[state.focused].kind === 'tab'
            && focusables[state.focused].target === t.id;
        const cls = 'cp-tab'
                  + (isActive ? ' cp-tab--active' : '')
                  + (isFocused ? ' cp-focused' : '');
        html += '<div class="' + cls + '"'
              +   ' onclick="dauntlessEvent(\'configuration/tab:' + t.id + '\')">'
              +     escapeHtmlCP(t.label)
              + '</div>';
    }
    return html;
}

function _cpRenderGraphicsBody(state, focusables) {
    const focused = focusables[state.focused] || {};
    const isFoc = (target) => focused.kind === 'ctrl' && focused.target === target;
    const s = state.settings;
    let html = '';

    // Anti-aliasing — five-way segmented control, mirroring the AI Difficulty
    // row below. SMAA (post-process) and MSAA (multisample geometry) are
    // mutually exclusive, so they are one setting rather than two toggles.
    // Segments above the driver's GL_MAX_SAMPLES are OMITTED rather than shown
    // disabled: an option this machine cannot deliver should not be offered.
    const aaLabels  = ['Off', 'SMAA', '2×', '4×', '8×'];
    const aaSamples = [0, 0, 2, 4, 8];
    const aaMax = (typeof s.max_msaa_samples === 'number') ? s.max_msaa_samples : 8;
    const aa = (typeof s.aa_mode === 'number') ? s.aa_mode : 1;
    html += '<div class="cp-row' + (isFoc('aa_mode') ? ' cp-focused' : '') + '">'
          +     '<span class="cp-label">Anti-aliasing</span>'
          +     '<div class="cp-segmented">';
    for (let i = 0; i < aaLabels.length; ++i) {
        if (aaSamples[i] > aaMax) continue;
        html += '<button class="cp-toggle' + (aa === i ? ' cp-toggle--on' : '') + '"'
              +    ' onclick="dauntlessEvent(\'configuration/aa_mode:' + i + '\')">'
              +    aaLabels[i]
              + '</button>';
    }
    html += '</div></div>';

    html += _cpToggleRow('Space Dust', 'dust', s.dust_on, isFoc);
    html += _cpToggleRow('Full Screen', 'fullscreen', s.fullscreen_on, isFoc);

    // FOV slider — listen on 'change' (released), not 'input' (every
    // pixel), so dragging doesn't flood the CEF event channel.
    html += '<div class="cp-row' + (isFoc('fov') ? ' cp-focused' : '') + '">'
          +   '<div class="cp-row__label">Exterior Camera FOV</div>'
          +   '<div class="cp-row__control">'
          +     '<input class="cp-slider" type="range" min="25" max="55" step="5"'
          +        ' value="' + s.fov_deg + '"'
          +        ' onchange="dauntlessEvent(\'configuration/fov:\' + this.value)">'
          +     '<span class="cp-slider-value">' + s.fov_deg + '°</span>'
          +   '</div>'
          + '</div>';

    // ── Modern VFX group ─────────────────────────────────────────────
    html += '<hr class="cp-divider">';
    html += '<div class="cp-group-header">Modern VFX</div>';

    // Master toggles, in CP_MASTERS order. Each drives several renderer
    // effects; see MASTER_TOGGLES in configuration_panel.py for the members.
    CP_MASTERS.forEach(function (m) {
        html += _cpToggleRow(m[1], m[0], s[m[0] + '_on'], isFoc);
    });
    // Camera Realism — three-way segmented control (Off / Medium / High) over
    // HDR, filmic, motion blur, modern lens flares and depth of field. Medium
    // (the default) leaves DOF off and halves the lens flare. Indexed by
    // configuration_panel.py's CAMERA_REALISM_* levels.
    const crLabels = ['Off', 'Medium', 'High'];
    const cr = (typeof s.camera_realism === 'number') ? s.camera_realism : 1;
    html += '<div class="cp-row' + (isFoc('camera_realism') ? ' cp-focused' : '') + '">'
          +     '<div class="cp-row__label">Camera Realism</div>'
          +     '<div class="cp-row__control"><div class="cp-segmented">';
    for (let i = 0; i < crLabels.length; ++i) {
        html += '<button class="cp-toggle' + (cr === i ? ' cp-toggle--on' : '') + '"'
              +    ' onclick="dauntlessEvent(\'configuration/camera_realism:' + i + '\')">'
              +    crLabels[i]
              + '</button>';
    }
    html += '</div></div></div>';

    CP_GRAPHICS_TRAILING.forEach(function (t) {
        html += _cpToggleRow(t[1], t[0], s[t[0] + '_on'], isFoc);
    });

    // Bridge rendering — three-way segmented control (Low / Medium / High):
    // the bridge's ambient-occlusion quality. High is meant for gaming GPUs.
    const bqLabels = ['Low', 'Medium', 'High'];
    const bq = (typeof s.bridge_quality === 'number') ? s.bridge_quality : 1;
    // Same label/control wrappers as _cpToggleRow, so it matches the On/Off
    // rows around it in the Modern VFX group.
    html += '<div class="cp-row' + (isFoc('bridge_quality') ? ' cp-focused' : '') + '">'
          +     '<div class="cp-row__label">Bridge Rendering</div>'
          +     '<div class="cp-row__control"><div class="cp-segmented">';
    for (let i = 0; i < bqLabels.length; ++i) {
        html += '<button class="cp-toggle' + (bq === i ? ' cp-toggle--on' : '') + '"'
              +    ' onclick="dauntlessEvent(\'configuration/bridge_quality:' + i + '\')">'
              +    bqLabels[i]
              + '</button>';
    }
    html += '</div></div></div>';

    html += _cpResetRow('graphics',
                        focused.kind === 'ctrl'
                        && focused.target === CP_RESET_TARGETS.graphics);

    return html;
}

function _cpRenderGameplayBody(state, focusables) {
    const focused = focusables[state.focused] || {};
    const isFoc = (target) => focused.kind === 'ctrl' && focused.target === target;
    const s = state.settings;
    let html = '';

    // Subtitles toggle
    html += '<div class="cp-row' + (isFoc('subtitles') ? ' cp-focused' : '') + '">'
          +     '<span class="cp-label">Subtitles</span>'
          +     '<button class="cp-toggle' + (s.subtitles_on ? ' cp-toggle--on' : '') + '"'
          +        ' onclick="dauntlessEvent(\'configuration/toggle:subtitles\')">'
          +       (s.subtitles_on ? 'On' : 'Off')
          +     '</button>'
          + '</div>';

    // Disable Annoying Dialogue toggle
    html += '<div class="cp-row' + (isFoc('disable_annoying_dialogue') ? ' cp-focused' : '') + '">'
          +     '<span class="cp-label">Disable Annoying Dialogue</span>'
          +     '<button class="cp-toggle' + (s.disable_annoying_dialogue_on ? ' cp-toggle--on' : '') + '"'
          +        ' onclick="dauntlessEvent(\'configuration/toggle:disable_annoying_dialogue\')">'
          +       (s.disable_annoying_dialogue_on ? 'On' : 'Off')
          +     '</button>'
          + '</div>';

    // AI Difficulty — three-way segmented control (Easy / Medium / Hard).
    // Clicking a segment sends configuration/ai_difficulty:<index>.
    const aiLabels = ['Easy', 'Medium', 'Hard'];
    const ai = (typeof s.ai_difficulty === 'number') ? s.ai_difficulty : 1;
    html += '<div class="cp-row' + (isFoc('ai_difficulty') ? ' cp-focused' : '') + '">'
          +     '<span class="cp-label">AI Difficulty</span>'
          +     '<div class="cp-segmented">';
    for (let i = 0; i < aiLabels.length; ++i) {
        html += '<button class="cp-toggle' + (ai === i ? ' cp-toggle--on' : '') + '"'
              +    ' onclick="dauntlessEvent(\'configuration/ai_difficulty:' + i + '\')">'
              +    aiLabels[i]
              + '</button>';
    }
    html += '</div></div>';

    html += _cpResetRow('gameplay',
                        focused.kind === 'ctrl'
                        && focused.target === CP_RESET_TARGETS.gameplay);

    return html;
}

// Audio tab — a 0-100 slider per channel, then 3D Audio and Reset. The sliders
// work like the FOV slider: 'change' (released), not 'input', so a drag does
// not flood the CEF event channel.
function _cpRenderAudioBody(state, focusables) {
    const focused = focusables[state.focused] || {};
    const isFoc = (target) => focused.kind === 'ctrl' && focused.target === target;
    const s = state.settings;
    let html = '';

    CP_AUDIO_VOLUMES.forEach(function (v) {
        const key = v[0];
        const level = (typeof s[key] === 'number') ? s[key] : 100;
        html += '<div class="cp-row' + (isFoc(key) ? ' cp-focused' : '') + '">'
              +   '<div class="cp-row__label">' + escapeHtmlCP(v[1]) + '</div>'
              +   '<div class="cp-row__control">'
              +     '<input class="cp-slider" type="range" min="0" max="100" step="1"'
              +        ' value="' + level + '"'
              +        ' onchange="dauntlessEvent(\'configuration/volume:' + key + ':\' + this.value)">'
              +     '<span class="cp-slider-value">' + level + '</span>'
              +   '</div>'
              + '</div>';
    });

    // Off switches off Doppler pitch shift only; panning and distance stay.
    html += _cpToggleRow('3D Audio', 'audio_3d', s.audio_3d_on !== false, isFoc);

    html += _cpResetRow('audio',
                        focused.kind === 'ctrl'
                        && focused.target === CP_RESET_TARGETS.audio);

    return html;
}

// Controls tab — one rebind row per action, grouped by category, plus a
// Reset to Defaults row. The key button fires configuration/rebind:<action>,
// which puts Python into capture; the host loop then scans for the pressed key
// and sends configuration/bind:<action>:<KEY>.
function _cpRenderControlsBody(state, focusables) {
    const focused = focusables[state.focused] || {};
    const isRebindFoc = (id) => focused.kind === 'rebind' && focused.target === id;
    const rows = state.controls || [];
    let html = '';
    let lastCat = null;
    for (let i = 0; i < rows.length; ++i) {
        const c = rows[i];
        if (c.category !== lastCat) {
            if (lastCat !== null) html += '<hr class="cp-divider">';
            html += '<div class="cp-group-header">' + escapeHtmlCP(c.category) + '</div>';
            lastCat = c.category;
        }
        const capturing = state.capturing_action === c.id;
        const keyTxt = capturing ? '…' : (c.key || '—');
        html += '<div class="cp-row' + (isRebindFoc(c.id) ? ' cp-focused' : '') + '">'
              +     '<span class="cp-label">' + escapeHtmlCP(c.label) + '</span>'
              +     '<button class="cp-toggle cp-row__key' + (capturing ? ' cp-toggle--on' : '') + '"'
              +        ' onclick="dauntlessEvent(\'configuration/rebind:' + c.id + '\')">'
              +       escapeHtmlCP(keyTxt)
              +     '</button>'
              + '</div>';
    }
    const isResetFoc = focused.kind === 'ctrl' && focused.target === 'controls_reset';
    html += '<hr class="cp-divider">';
    html += '<div class="cp-row' + (isResetFoc ? ' cp-focused' : '') + '">'
          +     '<span class="cp-label">Reset to Defaults</span>'
          +     '<button class="cp-toggle"'
          +        ' onclick="dauntlessEvent(\'configuration/controls_reset\')">Reset</button>'
          + '</div>';
    return html;
}

// Bridges tab — the ship->bridge matrix, two views inside the tab body.
// List view: the mapped rows with Edit/Remove, then the Default row (the
// bridge every unmapped ship gets; Edit only — it can never be removed),
// an "Add Mapping" button and the Reset row. Add view (state.bridges.adding):
// a scrollable ship list (unmapped ships only — Python enforces "each ship
// once" by never offering a mapped one), a bridge picker, and Cancel/Save.
// Edit (edit_ship set) is the add view with the ship fixed: no ship list,
// the picker starts on the row's current bridge, Save re-points it.
// Python owns the view flag; ESC on the add view is its Cancel.
// No native select element: CEF OSR has no popup surface for one.
// Vocabulary: the UI says "mapping"/"mapped"; "pin" is the internal name.
function _cpRenderBridgesBody(state, focusables) {
    const focused = focusables[state.focused] || {};
    const isFoc = (kind, target) => focused.kind === kind && focused.target === target;
    const b = state.bridges || {pins: [], ships: [], bridges_available: [],
                                adding: false, edit_ship: null, edit_default: false,
                                add_ship: null, add_bridge: null, can_add: false,
                                default: {bridge: '', bridge_label: '', bridge_missing: false}};
    return b.adding ? _cpRenderBridgesAddView(b, isFoc)
                    : _cpRenderBridgesListView(b, isFoc);
}

// Row-action icons. Inline SVG: no font or asset dependency, and
// currentColor picks up the cp-toggle text colour in every state.
const CP_ICON_PENCIL =
    '<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">'
  +   '<path d="M11.5 1.5l3 3L5 14H2v-3z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/>'
  +   '<path d="M9.5 3.5l3 3" stroke="currentColor" stroke-width="1.5"/>'
  + '</svg>';
const CP_ICON_CROSS =
    '<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">'
  +   '<path d="M3 3l10 10M13 3L3 13" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>'
  + '</svg>';

// An icon button with page-drawn hover text. The host's CefDisplayHandler
// implements no OnTooltip, so title= shows nothing under OSR; the tip is a
// CSS ::after on [data-tip], shown on :hover and on keyboard focus.
function _cpIconButton(tip, icon, focused, onclick) {
    return '<button class="cp-toggle cp-iconbtn' + (focused ? ' cp-focused' : '') + '"'
         +   ' data-tip="' + tip + '" aria-label="' + tip + '"'
         +   ' onclick="' + onclick + '">' + icon + '</button>';
}

function _cpRenderBridgesListView(b, isFoc) {
    let html = '';
    html += '<div class="cp-group-header">Mapped</div>';
    if (b.pins.length === 0) {
        html += '<div class="sc-note">No ships mapped.</div>';
    }
    b.pins.forEach(function (p) {
        const shipTxt = escapeHtmlCP(p.ship_label)
                      + (p.ship_missing ? ' <span class="cp-bridges__missing">(not playable)</span>' : '');
        const bridgeTxt = escapeHtmlCP(p.bridge_label)
                        + (p.bridge_missing ? ' <span class="cp-bridges__missing">(missing)</span>' : '');
        html += '<div class="cp-row cp-bridges__pin">'
              +     '<span class="cp-label cp-bridges__ship">' + shipTxt + '</span>'
              +     '<span class="cp-label cp-bridges__bridge">' + bridgeTxt + '</span>'
              +     _cpIconButton('Edit mapping', CP_ICON_PENCIL, isFoc('bridge_edit', p.ship),
                                    "dauntlessEvent('configuration/bridge:edit:" + _cpEventArg(p.ship) + "')")
              +     _cpIconButton('Remove mapping', CP_ICON_CROSS, isFoc('bridge_remove', p.ship),
                                    "dauntlessEvent('configuration/bridge:remove:" + _cpEventArg(p.ship) + "')")
              + '</div>';
    });

    // The Default row: what every unmapped ship gets. Editable, never
    // removable, so no ✕ — and rendered even when no ship is mapped.
    const d = b.default || {bridge: '', bridge_label: '', bridge_missing: false};
    const defaultTxt = escapeHtmlCP(d.bridge_label)
                     + (d.bridge_missing ? ' <span class="cp-bridges__missing">(missing)</span>' : '');
    html += '<div class="cp-row cp-bridges__pin cp-bridges__default">'
          +     '<span class="cp-label cp-bridges__ship">Default</span>'
          +     '<span class="cp-label cp-bridges__bridge">' + defaultTxt + '</span>'
          +     _cpIconButton('Edit default', CP_ICON_PENCIL, isFoc('ctrl', 'bridge_edit_default'),
                              "dauntlessEvent('configuration/bridge:edit_default')")
          + '</div>';

    const canOpen = b.ships.length > 0;
    html += '<div class="cp-bridges__addrow">'
          +   '<button class="cp-toggle cp-bridges__openbtn' + (canOpen ? '' : ' cp-toggle--disabled')
          +       (isFoc('ctrl', 'bridge_add_open') ? ' cp-focused' : '') + '"'
          +       (canOpen ? ' onclick="dauntlessEvent(\'configuration/bridge:add_open\')"' : ' disabled')
          +   '>Add Mapping</button>'
          + '</div>';
    if (!canOpen) {
        html += '<div class="sc-note">Every ship is mapped.</div>';
    }

    html += '<div class="sc-note">Changes apply the next time your ship is created.</div>';

    // Inlined rather than via _cpResetRow: the action needs the literal
    // string 'configuration/reset:bridges' in source (not built by
    // concatenating a variable section name) for the structural test that
    // greps the JS source text for every dispatched action.
    html += '<hr class="cp-divider">';
    html += '<div class="cp-row' + (isFoc('ctrl', 'reset_bridges') ? ' cp-focused' : '') + '">'
          +   '<span class="cp-label">Reset to Defaults</span>'
          +   '<button class="cp-toggle"'
          +      ' onclick="dauntlessEvent(\'configuration/reset:bridges\')">Reset</button>'
          + '</div>';
    return html;
}

function _cpRenderBridgesAddView(b, isFoc) {
    let html = '';
    const editing = !!b.edit_ship || !!b.edit_default;
    html += '<div class="cp-group-header">' + (editing ? 'Edit Mapping' : 'Add Mapping') + '</div>';
    html += '<div class="cp-bridges__add">';
    if (editing) {
        // The ship is fixed: show it where the list would be. Its label
        // comes from the row being edited (labels live on pins, not ships);
        // the Default row has no ship and reads "Default".
        const row = b.pins.find(p => p.ship === b.edit_ship);
        const fixed = b.edit_default ? 'Default' : (row ? row.ship_label : b.edit_ship);
        html += '<div class="cp-bridges__fixed">'
              +   '<span class="cp-label">' + escapeHtmlCP(fixed) + '</span>'
              + '</div>';
    } else {
        html += '<div class="cp-bridges__ships">';
        b.ships.forEach(function (s) {
            const sel = s.id === b.add_ship;
            html += '<div class="sc-row' + (sel ? ' sc-row--selected' : '')
                  +   (isFoc('bridge_ship', s.id) ? ' cp-focused' : '') + '"'
                  +   ' onclick="dauntlessEvent(\'configuration/bridge:ship:' + _cpEventArg(s.id) + '\')">'
                  +   escapeHtmlCP(s.label)
                  + '</div>';
        });
        html += '</div>';
    }
    html +=   '<div class="cp-bridges__picker">';
    b.bridges_available.forEach(function (x) {
        const on = x.id === b.add_bridge;
        html += '<button class="cp-toggle cp-bridges__pick' + (on ? ' cp-toggle--on' : '')
              +   (isFoc('bridge_pick', x.id) ? ' cp-focused' : '') + '"'
              +   ' onclick="dauntlessEvent(\'configuration/bridge:bridge:' + _cpEventArg(x.id) + '\')">'
              +   escapeHtmlCP(x.label)
              + '</button>';
    });
    html +=   '</div>';
    html += '</div>';

    // Cancel / Save at the foot of the body; the panel's own Done footer
    // stays put (choosing another tab or Done also discards the add).
    html += '<div class="cp-bridges__actions">'
          +   '<button class="cp-toggle' + (isFoc('ctrl', 'bridge_cancel') ? ' cp-focused' : '') + '"'
          +       ' onclick="dauntlessEvent(\'configuration/bridge:cancel\')">Cancel</button>'
          +   '<button class="cp-toggle' + (b.can_add ? ' cp-toggle--on' : ' cp-toggle--disabled')
          +       (isFoc('ctrl', 'bridge_add') ? ' cp-focused' : '') + '"'
          +       (b.can_add ? ' onclick="dauntlessEvent(\'configuration/bridge:add\')"' : ' disabled')
          +   '>Save</button>'
          + '</div>';
    return html;
}

// "Press a key…" capture overlay, created/removed on demand so we don't have to
// reserve a slot in hello.html. Shown whenever Python is mid-capture.
function _cpUpdateCaptureOverlay(state) {
    const root = document.getElementById('configuration-panel');
    if (!root) return;
    let ov = document.getElementById('cp-capture-overlay');
    if (!state || !state.capturing_action) {
        if (ov) ov.remove();
        return;
    }
    if (!ov) {
        ov = document.createElement('div');
        ov.id = 'cp-capture-overlay';
        ov.className = 'cp-capture-modal';
        root.appendChild(ov);
    }
    ov.innerHTML =
        '<div class="cp-capture-box">'
      +   '<div class="cp-capture-title">Press a key for '
      +       escapeHtmlCP(state.capturing_label || '') + '</div>'
      +   '<div class="cp-capture-hint">Esc to cancel</div>'
      +   (state.controls_message
            ? '<div class="cp-capture-msg">' + escapeHtmlCP(state.controls_message) + '</div>'
            : '')
      + '</div>';
}

// Scroll offsets that must survive a body rebuild: the body itself plus
// each inner scroller, keyed by selector so a container that is absent
// after the rebuild (view changed) is simply skipped.
const CP_SCROLLERS = ['.cp-bridges__ships'];

function _cpCaptureScroll(body) {
    const out = {body: body.scrollTop};
    CP_SCROLLERS.forEach(sel => {
        const el = body.querySelector(sel);
        if (el) out[sel] = el.scrollTop;
    });
    return out;
}

function _cpRestoreScroll(body, scrolled) {
    body.scrollTop = scrolled.body;
    CP_SCROLLERS.forEach(sel => {
        if (!(sel in scrolled)) return;
        const el = body.querySelector(sel);
        if (el) el.scrollTop = scrolled[sel];
    });
}

function setConfigurationPanel(state) {
    const root = document.getElementById('configuration-panel');
    if (!root) return;
    if (!state || state.visible !== true) {
        _cpUpdateCaptureOverlay(null);
        root.style.display = 'none';
        return;
    }
    const focusables = _cpFocusableList(state);
    const tabstrip = document.getElementById('cp-tabstrip');
    if (tabstrip) tabstrip.innerHTML = _cpRenderTabstrip(state, focusables);
    const body = document.getElementById('cp-body');
    if (body) {
        // innerHTML replaces the tab body wholesale on every push, and a
        // push follows every click (the click changes the payload), so any
        // scroll position inside the body would snap back to 0 — picking a
        // ship in the Bridges add list scrolled the pick out of view. Read
        // the scrolling containers' offsets before the swap, restore after.
        const scrolled = _cpCaptureScroll(body);
        if (state.selected_tab === 'graphics') {
            body.innerHTML = _cpRenderGraphicsBody(state, focusables);
        } else if (state.selected_tab === 'gameplay') {
            body.innerHTML = _cpRenderGameplayBody(state, focusables);
        } else if (state.selected_tab === 'audio') {
            body.innerHTML = _cpRenderAudioBody(state, focusables);
        } else if (state.selected_tab === 'controls') {
            body.innerHTML = _cpRenderControlsBody(state, focusables);
        } else if (state.selected_tab === 'bridges') {
            body.innerHTML = _cpRenderBridgesBody(state, focusables);
        } else {
            body.innerHTML = '';
        }
        _cpRestoreScroll(body, scrolled);
    }
    _cpUpdateCaptureOverlay(state);
    root.style.display = 'flex';
}
