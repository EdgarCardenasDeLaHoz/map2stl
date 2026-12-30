<template>
  <!-- Three.js model viewer — display:none toggled by switchView() -->
  <!-- input/change bubble up from every Extrude control (including preset and
       vanilla-module dispatches), which is when the scale/bed readouts recompute. -->
  <div id="modelContainer" class="model-container hidden" @input="onFormInput" @change="formTick++">
    <div class="model-layout">
      <div class="model-viewport">
        <div id="modelViewer"></div>
        <div id="modelEmptyState" class="model-empty-state">
          <span style="font-size:40px;">{{ emptyState.icon }}</span>
          <span>{{ emptyState.text }}</span>
        </div>
        <ViewerHeights />
        <div class="model-overlay">
          <!-- F-CUT: which cut the model shows (the Cut card picks it). Part of the caption, above its text, so it never covers it. -->
          <span v-if="activeCutItem && hasMesh" id="cutChip" class="cut-chip">✂ Cut: {{ activeCutItem.name }}</span>
          <span id="modelStatus">No model generated</span>
          <span v-if="scaleText" id="modelScaleInfo" class="model-scale-info"
                title="Horizontal scale from the DEM bbox and Resolution (mm/px); vertical relative to that scale (1× = true scale)">{{ scaleText }}</span>
        </div>

        <!-- Model | Pieces | Print views (F-VIEWMODES). Wrappers let drags through to the orbit
             controls; only the controls take pointer events. Hidden while there is no mesh. -->
        <div v-show="hasMesh" class="vm-layer">
          <div class="vm-switch vm-chip" role="radiogroup" aria-label="View">
            <button v-for="m in VIEW_MODES" :key="m.id" type="button" role="radio"
                    :aria-checked="viewMode === m.id" :class="{ on: viewMode === m.id }"
                    @click="viewMode = m.id">{{ m.label }}</button>
          </div>

          <!-- Print view (F-VIEWMODES phase C): the controls are the Print and Result cards in the
               side panel; only what belongs on the 3D view floats here (layer bar, colours, legend). -->
          <template v-if="viewMode === 'print' && showSlice">
            <div class="vm-printbar vm-chip" aria-label="Layer bar">
              <label class="vm-explode vm-layer-row">Layer
                <input type="range" min="1" :max="layerCount" step="1" :value="layerNo" aria-label="Layer"
                       @input="onLayer">
                <span class="vm-layer-text">{{ layerLabel }}</span>
              </label>
            </div>
            <div class="vm-pieces vm-print vm-chip" aria-label="Print colours">
              <label class="vm-explode">Colour by
                <select v-model="colorBy" aria-label="Colour the layers by" @change="onColorBy">
                  <option v-for="m in COLOR_MODES" :key="m.id" :value="m.id">{{ m.label }}</option>
                </select>
              </label>
              <div v-if="legend" class="vm-glegend" aria-label="Legend">
                <template v-if="legend.mode === 'type'">
                  <label v-for="it in legend.items" :key="it.name" class="vm-leg-row">
                    <i class="vm-leg-sw" :style="{ background: it.color }"></i>
                    <span>{{ it.label }}</span>
                    <input type="checkbox" class="mswitch" role="switch" :aria-label="'Show ' + it.label"
                           :checked="it.visible" @change="onTypeVisible(it.name, $event)">
                  </label>
                </template>
                <template v-else>
                  <div class="vm-leg-bar" :style="{ background: legend.gradient }"></div>
                  <div class="vm-leg-vals"><span>{{ legend.minText }}</span><span>{{ legend.midText }}</span><span>{{ legend.maxText }}</span></div>
                  <div class="vm-note">{{ legend.label }} ({{ legend.unit }}), 2nd to 98th percentile</div>
                </template>
              </div>
              <label class="vm-explode vm-switch-row">Show travel
                <input type="checkbox" class="mswitch" role="switch" aria-label="Show travel moves"
                       :checked="travelOn" @change="onTravel">
              </label>
            </div>
          </template>

          <!-- Pieces view (F-VIEWMODES phase B): the split job's pieces, one colour each. -->
          <template v-if="viewMode === 'pieces'">
            <div v-if="!splitOn" class="vm-placeholder vm-chip vm-card">
              <div>Turn on Split into pieces to see the pieces</div>
              <button type="button" class="vm-btn" @click="setSplit(true)">Turn on Split into pieces</button>
            </div>
            <div v-else-if="splitRunning" class="vm-placeholder vm-chip vm-card">
              <div>Splitting… {{ splitPct }}%</div>
              <div class="vm-prog"><div :style="{ width: splitPct + '%' }"></div></div>
              <div class="vm-note">{{ splitMsg }}</div>
              <button type="button" class="vm-btn" @click="cancelSplit">Cancel</button>
            </div>
            <div v-else-if="!pieces.length" class="vm-placeholder vm-chip vm-card">
              <div>No pieces yet for these settings</div>
              <button type="button" class="vm-btn vm-primary" @click="splitNow">Split now</button>
              <div class="vm-note">Runs the same job as the download, so the download reuses it.</div>
              <div v-if="splitError" class="vm-note vm-err">{{ splitError }}</div>
            </div>
            <template v-else>
              <div class="vm-pieces vm-chip" aria-label="Pieces">
                <div class="vm-pieces-head">
                  <b>{{ pieces.length }} pieces · {{ gridLabel }}</b>
                  <span><button type="button" class="vm-link" @click="setAllPieces(true)">All</button> ·
                    <button type="button" class="vm-link" @click="setAllPieces(false)">None</button></span>
                </div>
                <div class="vm-pieces-list">
                  <div v-for="p in pieces" :key="p.key" class="vm-prow" :class="{ sel: selectedPiece === p.key }"
                       @click="pickPiece(p.key)">
                    <span class="vm-dot" :style="{ background: p.color }"></span>
                    <span class="vm-pkey">{{ p.key }}</span>
                    <span class="vm-psize">{{ p.sizeText }}</span>
                    <input type="checkbox" class="mswitch" role="switch" :aria-label="'Show ' + p.key"
                           :checked="pieceShown[p.key] !== false" @click.stop
                           @change="onPieceSwitch(p.key, $event)">
                  </div>
                </div>
                <label class="vm-explode">Explode
                  <input type="range" min="0" max="30" step="1" :value="explodeMm" aria-label="Explode in mm"
                         @input="onExplode">
                  <span>{{ explodeMm }} mm</span>
                </label>
                <button v-if="selectedPiece" type="button" class="vm-btn" @click="toggleIsolate">
                  {{ isolated ? 'Show all' : 'Isolate ' + selectedPiece }}</button>
              </div>
              <div class="vm-info vm-chip">
                <span class="vm-scale">Split in {{ splitSeconds }} s</span>
                <button type="button" class="vm-link" :class="{ 'vm-stale': piecesStale }" @click="splitNow">
                  {{ piecesStale ? 'Settings changed — Split again' : 'Split again' }}</button>
              </div>
            </template>
          </template>

          <template v-if="viewMode === 'model'">
            <div class="vm-toolbar vm-chip" role="toolbar" aria-label="Model style">
              <button type="button" :class="{ on: styleKind === 'height' }" title="Colour by height"
                      @click="setStyle('height')"><span class="vm-ic">▲</span>Height</button>
              <button type="button" :class="{ on: styleKind === 'satellite' }" title="Drape the satellite image"
                      @click="setStyle('satellite')"><span class="vm-ic">◉</span>Satellite</button>
              <button type="button" :class="{ on: styleKind === 'layers' }" title="One colour per layer, with a legend"
                      @click="setStyle('layers')"><span class="vm-ic">○</span>Layers</button>
              <button type="button" :class="{ on: wireOn }" :aria-pressed="wireOn" title="Overlay the mesh wireframe"
                      @click="toggleWire"><span class="vm-ic">#</span>Wireframe</button>
            </div>

            <div v-if="styleKind === 'height' && colorbar" class="vm-bar vm-chip" aria-label="Height in mm">
              <div class="vm-bar-grad" :style="{ background: colorbar.css }"></div>
              <div class="vm-bar-labels"><span v-for="(t, i) in colorbar.ticks" :key="i">{{ t }}</span></div>
            </div>

            <div v-if="styleKind === 'layers' && layers.length" class="vm-legend vm-chip" aria-label="Layers legend">
              <div v-for="l in layers" :key="l.label" class="vm-legend-row">
                <span class="vm-legend-dot" :style="{ background: l.color }"></span>
                <span class="vm-legend-name">{{ l.label }}</span>
                <input type="checkbox" class="mswitch" role="switch" :aria-label="'Show ' + l.label"
                       :checked="l.visible" @change="setLayer(l.label, ($event.target as HTMLInputElement).checked)">
              </div>
              <button type="button" class="vm-legend-all" @click="showAllLayers">All</button>
            </div>

            <div class="vm-info vm-chip">
              <label v-if="styleKind === 'height'" class="vm-ramp">Ramp
                <select aria-label="Height ramp" :value="lastRamp" @input="onRamp">
                  <option value="terrain">Terrain</option>
                  <option value="viridis">Viridis</option>
                  <option value="gray">Gray</option>
                </select>
              </label>
              <span v-if="scaleText" class="vm-scale">{{ scaleText }}</span>
            </div>
          </template>
        </div>
      </div>

      <div id="modelSidebarResizeHandle" class="settings-resize-handle" title="Drag to resize panel"></div>

      <!-- Right panel, top to bottom: Printed size, Size, Pieces, Layers (city), Download, More
           (F-EXTRUDEPANEL; docs/plans/active/F-EXTRUDEPANEL-extrude-panel-cleanup.md). Drill-ins and
           More sections hide with v-show, never v-if: control ids are the interface the modules read
           (model-viewer.js auto-rebuild, export-handlers.js): every id stays in the DOM. -->
      <div id="modelRightPanel" class="dem-right-panel model-sidebar">
        <div class="dem-controls" id="modelControls">
          <div class="dem-controls-inner model-cards">

            <!-- Progress bar (visible while a build or export is running) -->
            <div id="modelProgress" class="model-progress hidden">
              <div class="progress-bar-container">
                <div id="modelProgressBar" class="progress-bar"></div>
              </div>
              <span id="modelProgressText">Building...</span>
              <!-- Shown only while an export is polling; export-handlers.js
                   toggles it. The server has no cancel route, so this abandons
                   the task client-side and lets it expire. -->
              <button id="modelProgressCancel" type="button" class="dem-cancel-btn hidden"
                      aria-label="Cancel export"
                      title="Stop waiting for this export"
                      @click="cancelExport">✕ Cancel</button>
            </div>

            <!-- ═══ PRINT (Print view only) ═══ -->
            <section v-if="panelMode === 'print'" class="mcard mgroup" aria-label="Print">
              <div class="mcap">Print</div>
              <div class="grow"><div class="mname">Printer</div><span class="mhint">{{ PRINTER_NAME }}</span></div>
              <div class="grow">
                <div class="mname">Piece</div>
                <select v-model="printPiece" class="mselect vm-pselect" aria-label="Piece to slice" :disabled="sliceRunning || !printOptions.length">
                  <option v-for="o in printOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
                </select>
              </div>
              <div class="grow">
                <div class="mname">Profile</div>
                <select v-model="printProfile" class="mselect vm-pselect" aria-label="Print profile" :disabled="sliceRunning"
                        :title="profileNote">
                  <option v-for="p in printProfiles" :key="p.id" :value="p.id">{{ p.label }}</option>
                </select>
              </div>
              <div v-if="profileNote" class="mhint vm-pnote">{{ profileNote }}</div>
              <template v-if="!splitTask">
                <template v-if="splitRunning">
                  <div class="vm-prog vm-prog-full"><div :style="{ width: splitPct + '%' }"></div></div>
                  <div class="mhint vm-pnote">Preparing the pieces… {{ splitPct }}% · {{ splitMsg }}
                    <button type="button" class="mcap-link" @click="cancelSplit">Cancel</button></div>
                </template>
                <template v-else>
                  <div v-if="splitError" class="mhint warn vm-pnote">{{ splitError }}</div>
                  <div class="mhint vm-pnote">Slicing needs the model cut into pieces first. This can take a minute.</div>
                  <button type="button" class="btn btn-secondary mdownload vm-pbtn" @click="splitNow">Prepare print pieces</button>
                </template>
              </template>
              <div v-if="sliceStale" class="mhint warn vm-pnote">The split changed — slice again</div>
              <button type="button" class="btn btn-primary mdownload vm-pbtn" :disabled="!splitTask || !printPiece || sliceRunning"
                      @click="sliceNow">{{ slice ? 'Slice again' : 'Slice' }}</button>
              <template v-if="sliceRunning">
                <div class="vm-prog vm-prog-full"><div :style="{ width: slicePct + '%' }"></div></div>
                <div class="mhint vm-pnote">{{ slicePct }}% · {{ sliceMsg }}</div>
              </template>
              <div v-if="sliceError" class="mhint vm-pnote vm-err">{{ sliceError }}</div>
            </section>

            <!-- ═══ RESULT (Print view, after a slice) ═══ -->
            <section v-if="panelMode === 'print' && showSlice" class="mcard mgroup" aria-label="Result">
              <div class="mcap">Result</div>
              <div class="grow"><div class="mname">Print time</div><span class="vm-val">{{ statTime }}</span></div>
              <div class="grow"><div class="mname">Filament</div><span class="vm-val">{{ statFilament }}</span></div>
              <div class="grow"><div class="mname">Layers</div><span class="vm-val">{{ layerCount }}</span></div>
              <div class="vm-print-btns">
                <button type="button" class="vm-btn" :disabled="curaBusy" @click="openInCura">Open in Cura ↗</button>
                <a class="vm-btn vm-dl" :href="gcodeHref" download>⬇ G-code</a>
              </div>
              <div v-if="curaNote" class="mhint vm-pnote" :class="{ 'vm-err': curaFailed }">{{ curaNote }}</div>
            </section>

            <!-- ═══ PRINTED SIZE ═══ -->
            <section v-show="panelMode !== 'print'" class="mcard">
              <div class="mcap">Printed size
                <a class="mcap-link" :href="guideLink" target="_blank" rel="noopener"
                   title="Open the step-by-step guide (new tab)">? Guide</a></div>
              <div id="modelPrintSize" class="mbig">{{ sizeText || '—' }}</div>
              <div v-if="printedNote" class="mhint">{{ printedNote }}</div>
              <!-- The one fit line: green when it fits, else an amber badge with the two ways out. -->
              <div v-if="bedFit && bedFit.fits" class="mfit ok">✓ Fits the {{ bedName }} bed</div>
              <div v-else-if="bedFit && splitOn" class="mfit">Printed in {{ gridText }} pieces</div>
              <div v-else-if="bedFit" class="mbadge">
                <span>Bigger than the {{ bedName }} bed</span>
                <span class="mbadge-links">
                  <button type="button" class="alink" title="Size the model to fill the printer bed" @click="fillBed">Fit bed</button>
                  ·
                  <button type="button" class="alink" title="Cut the model into pieces that fit the bed"
                          @click="setSplit(true)">Split {{ bedFit.cols }} × {{ bedFit.rows }}</button>
                </span>
              </div>
            </section>

            <!-- ═══ CUT (F-CUT) ═══ -->
            <CutCard v-show="panelMode === 'model'" :whole-width-mm="scale?.widthMm ?? 0"
                     :whole-depth-mm="scale?.depthMm ?? 0" :m-per-mm="scale?.mPerMm ?? 0" />

            <!-- ═══ SIZE ═══ -->
            <section v-show="panelMode === 'model'" class="mcard">
              <div class="mcap">Size
                <button type="button" class="mcap-link" title="Fill the bed, true-scale height, 5 mm base"
                        @click="resetModel">Reset</button></div>

              <div class="mrow">
                <label for="bedSizeSelect" class="mname">Printer</label>
                <select id="bedSizeSelect" class="mselect" @change="onBedChange">
                  <option v-for="b in BED_PRESETS" :key="b.value" :value="b.value">{{ b.label }}</option>
                  <option value="custom">Custom…</option>
                </select>
              </div>
              <!-- Shown from the select's own value (bedValue), not by a change listener:
                   onMounted restores a saved "Custom…" before setupEventListeners attaches,
                   so a listener-driven row stayed hidden on reload. -->
              <div v-show="bedValue === 'custom'" id="bedCustomRow" class="mrow">
                <span class="mname">Bed (mm)</span>
                <span>
                  <input type="number" id="bedCustomW" class="ctrl-input-sm mnum" @input="onBedChange" value="220" min="50" max="1000" aria-label="Bed width (mm)">
                  ×
                  <input type="number" id="bedCustomH" class="ctrl-input-sm mnum" @input="onBedChange" value="220" min="50" max="1000" aria-label="Bed depth (mm)">
                </span>
              </div>

              <div class="mctl">
                <div class="mlbl"><label for="modelWidthSlider"
                    title="Length of the model's longest side, width or depth">Max size</label>
                  <span class="mval">
                    <input id="modelSizeInput" type="number" class="ctrl-input-sm mnum" step="1"
                           :min="widthMin" :value="Math.round(widthMm || 0)" :disabled="!demCols"
                           aria-label="Longest side (mm)" @input="onWidthType" @change="onWidthChange" @blur="widthDraft = null"> mm
                    <button type="button" class="mlink" title="Size the model to fill the printer bed" @click="fillBed">Fill bed</button></span></div>
                <!-- Writes #mmPerPixel, scaled so the longest side is this size; the exact mm/px is under Vertical & surface. -->
                <input id="modelWidthSlider" type="range" class="mrange" :min="widthMin" :max="widthMax" step="1"
                       :value="Math.round(widthMm || 0)" :disabled="!demCols" list="modelSizeTicks"
                       @input="onWidthInput" @change="onWidthChange">
                <datalist id="modelSizeTicks"><option v-for="t in widthTicks" :key="t" :value="t"></option></datalist>
              </div>

              <!-- Height drives exaggeration while the vertical scale is true scale, and the
                   relief height while it is fit-to-height (Auto picks fit above 20 km). -->
              <div class="mctl">
                <div class="mlbl"><label for="modelHeightSlider">Height</label><span class="mval">{{ heightText }}</span></div>
                <input id="modelHeightSlider" type="range" class="mrange"
                       :min="heightRange.min" :max="heightRange.max" :step="heightRange.step"
                       :value="heightDraft ?? heightValue" :title="heightRange.title"
                       @input="heightDraft = Number(($event.target as HTMLInputElement).value)"
                       @change="onHeightChange">
              </div>

              <div class="mctl">
                <div class="mlbl"><label for="exportBaseHeight">Base</label><span class="mval">{{ baseText }}</span></div>
                <input type="range" id="exportBaseHeight" class="mrange" value="5" min="0" max="30" step="0.5"
                       title="Solid base plate under the terrain">
              </div>
            </section>

            <!-- ═══ PIECES ═══ -->
            <!-- #puzzleControlsSection is the card. The two puzzle checkboxes stay in the DOM for the
                 export modules; the Split switch drives them. The Joints drill-in swaps the card body
                 (v-show), so every id stays present. -->
            <section v-show="panelMode === 'pieces'" class="mcard mgroup" id="puzzleControlsSection">
              <div class="mcap">Pieces</div>
              <div hidden>
                <input type="checkbox" id="puzzleEnabled">
                <input type="checkbox" id="cityPuzzleEnabled">
              </div>
              <div v-show="!jointsOpen">
                <div class="grow">
                  <div class="mname">Split into pieces</div>
                  <input type="checkbox" class="mswitch" role="switch" aria-label="Split into pieces"
                         :checked="splitOn" @change="onSplitToggle">
                </div>
                <div v-show="splitOn" id="puzzleParams">
                  <!-- Terrain grid: #splitCols x #splitRows. City grid: the largest piece, #cityPieceMm. -->
                  <div v-show="!isCity" class="grow">
                    <div class="mname">Grid</div>
                    <span>
                      <input type="number" id="splitCols" class="ctrl-input-sm mnum mnum-sm" value="3" min="1" max="20" aria-label="Columns (X)"
                             title="Number of columns in the puzzle grid">
                      ×
                      <input type="number" id="splitRows" class="ctrl-input-sm mnum mnum-sm" value="3" min="1" max="20" aria-label="Rows (Y)"
                             title="Number of rows in the puzzle grid">
                      <button type="button" class="alink" title="Set the grid to the fewest pieces that fit the bed"
                              @click="useBedGrid">Auto</button>
                    </span>
                  </div>
                  <div v-show="isCity" class="grow">
                    <label for="cityPieceMm" class="mname" title="Largest piece, tab included (bed less 5 mm by default); the grid and tab depth are chosen so every piece fits">Largest piece</label>
                    <span>
                      <input id="cityPieceMm" type="number" class="ctrl-input-sm mnum" value="200" min="30" max="1000" step="10"
                             @input="onPieceInput"> mm
                      <span v-if="bedFit" class="mhint">→ {{ bedFit.cols }} × {{ bedFit.rows }} pieces</span>
                    </span>
                  </div>
                  <div class="grow">
                    <div class="mname">Cut lines</div>
                    <div class="mseg mseg-inline" role="radiogroup" aria-label="Cut lines in the preview">
                      <button v-for="v in CUT_VIEWS" :key="v.id" type="button" role="radio"
                              :aria-checked="store.cutView === v.id" :class="{ on: store.cutView === v.id }"
                              :title="v.title" @click="setCutView(v.id)">{{ v.label }}</button>
                    </div>
                  </div>
                  <button type="button" class="grow grow-btn" @click="jointsOpen = true">
                    <span class="mname">Joints</span>
                    <span class="chev">{{ jointSummary }} ›</span>
                  </button>
                  <div class="grow">
                    <label for="puzzleLayout" class="mname"
                           title="Also write one 3MF per print bed with the pieces laid out side by side">Lay out on plates</label>
                    <input type="checkbox" id="puzzleLayout" class="mswitch" role="switch" checked>
                  </div>
                </div>
              </div>

              <!-- Joints drill-in -->
              <div v-show="jointsOpen">
                <button type="button" class="grow grow-back" @click="jointsOpen = false">‹ Pieces</button>
                <div class="grow">
                  <label for="splitKnobShape" class="mname" title="Tongue outline: notched (one wide tab across most of the edge: sturdiest, but it does not lock), dovetail (locks), classic rounded knob, a plain rectangular tab, or the square notch of prints made before 27 Sep 2026 (to reprint or extend one)">Knob shape</label>
                  <select id="splitKnobShape" class="mselect">
                    <option value="notched" selected>Notched (wide tab)</option>
                    <option value="dovetail">Dovetail</option>
                    <option value="classic">Classic (rounded)</option>
                    <option value="rectangular">Rectangular</option>
                    <option value="legacy">Square notch (April 2026)</option>
                  </select>
                </div>
                <div v-show="knobShapeVal === 'notched'" class="grow">
                  <div class="mstack" title="How many tabs share each edge. Each is capped at 100 mm divided by the count">
                    <div class="mname">Tabs per edge</div>
                    <div class="mhint">2 grip better and stop sliding along the seam; 1 for small pieces</div>
                  </div>
                  <div class="mseg mseg-inline mseg-auto" role="radiogroup" aria-label="Tabs per edge">
                    <button v-for="n in [1, 2]" :key="n" type="button" role="radio"
                            :aria-checked="tabsVal === n" :class="{ on: tabsVal === n }"
                            @click="setTabs(n)">{{ n }}</button>
                  </div>
                  <!-- The real control: kept in the DOM for the modules, out of sight. -->
                  <input id="splitTabsPerEdge" type="hidden" value="2">
                </div>
                <div class="grow">
                  <label for="splitKnobWidth" class="mname" title="Width of the tongue on each shared edge (mm). Blank: 30% of the smallest piece">Knob width</label>
                  <span><input type="number" id="splitKnobWidth" class="ctrl-input-sm mnum" value="" placeholder="Auto" min="0" max="200" step="1"> mm</span>
                </div>
                <div class="grow">
                  <label for="splitKnobDepth" class="mname" title="How far the tongue reaches into the neighbouring piece (mm). Blank: 15% of the smallest piece">Knob depth</label>
                  <span><input type="number" id="splitKnobDepth" class="ctrl-input-sm mnum" value="" placeholder="Auto" min="0" max="50" step="0.5"> mm</span>
                </div>
                <div class="grow">
                  <label for="splitClearance" class="mname" title="Gap taken off the groove side so printed pieces fit (mm). 0.45 suits a 0.4 mm nozzle; print the fit test to check yours">Clearance</label>
                  <span><input type="number" id="splitClearance" class="ctrl-input-sm mnum" value="0.45" min="0" max="2" step="0.05"> mm</span>
                </div>
                <div class="grow">
                  <label for="splitCornerRadius" class="mname" title="Rounds every outside corner of a piece outline (mm), so corners do not snag or split. 0: sharp corners">Corner radius</label>
                  <span><input type="number" id="splitCornerRadius" class="ctrl-input-sm mnum" value="0.5" min="0" max="5" step="0.1"> mm</span>
                </div>
                <div class="grow">
                  <label for="splitChamfer" class="mname" title="45 degree bevel on the bottom edge of each piece (mm), against elephant's foot. 0 = square bottom edge">Bottom bevel</label>
                  <span><input type="number" id="splitChamfer" class="ctrl-input-sm mnum" value="0.4" min="0" max="5" step="0.1"> mm</span>
                </div>
                <div class="grow">
                  <label for="puzzleEngrave" class="mname"
                         title="Engrave the piece id (r1c2) and a north arrow into each piece's underside, 0.6 mm deep">Engrave ids + north arrow</label>
                  <input type="checkbox" id="puzzleEngrave" class="mswitch" role="switch" checked>
                </div>
                <div class="grow">
                  <button id="puzzleFitTestBtn" type="button" class="alink"
                          title="Download an STL with one two-piece joint per clearance (0.2 to 0.5 mm), each labelled underneath">Print a fit-test joint</button>
                </div>
                <div class="grow grow-note">
                  <span class="mhint">{{ store.cutView === 'edit' ? 'Drag a red line in the preview to move that cut.'
                    : 'Choose Move under Cut lines to drag the cuts in the preview.' }}</span>
                  <button type="button" class="alink" title="Back to equal pieces" @click="resetCuts">Reset dragged cuts</button>
                </div>
              </div>
            </section>

            <BuildingHeightsCard v-if="isCity" />
            <!-- ═══ LAYERS (city regions) ═══ -->
            <!-- Every layer's real inputs stay rendered: export-handlers.js::_cityLayerSettings
                 queries [id^="cityLayer_"] and event-listeners-export.js listens by id. The segmented
                 Mode buttons set the state, then fire `change` on the real (hidden) controls. -->
            <section v-show="isCity && panelMode === 'model'" class="mcard mgroup">
              <div class="mcap">Layers
                <button type="button" class="mcap-link" title="Back to the default layers" @click="resetLayers">Reset</button></div>
              <div v-show="!layerOpen">
                <button v-for="l in topLayers" :key="l.id" type="button" class="grow grow-btn" @click="layerOpen = l.id">
                  <span class="lbl"><span class="ic">{{ l.icon }}</span><span class="mname">{{ l.label }}</span></span>
                  <span class="chev">{{ layerSummary(l) }} ›</span>
                </button>
                <div class="mhint mnote">Tap a layer for its mode and amount. Buildings also opens
                  Fortifications, City walls, Towers and Churches. Built-up area fills the settled land
                  (OSM landuse) under the buildings; Auto turns it on for models finer than 1:5000.</div>
              </div>
              <div v-for="l in topLayers" :key="l.id" v-show="layerOpen === l.id">
                <button type="button" class="grow grow-back" @click="layerOpen = null">‹ Layers <span class="grow-title">{{ l.label }}</span></button>
                <div class="grow">
                  <div class="mname">Mode</div>
                  <div class="mseg mseg-inline mseg-auto" role="radiogroup" :aria-label="l.label + ' mode'">
                    <button v-for="m in l.modes" :key="m" type="button" role="radio"
                            :aria-checked="l.enabled && !l.auto && l.mode === m" :class="{ on: l.enabled && !l.auto && l.mode === m }"
                            @click="setLayerMode(l, m)">{{ modeLabel(l, m) }}</button>
                    <button v-if="l.auto !== undefined" type="button" role="radio" :aria-checked="!!l.auto"
                            :class="{ on: l.auto }" title="On by itself for models finer than 1:5000"
                            @click="setLayerAuto(l)">Auto</button>
                    <button type="button" role="radio" :aria-checked="!l.enabled && !l.auto" :class="{ on: !l.enabled && !l.auto }"
                            @click="setLayerOff(l)">Off</button>
                  </div>
                  <!-- The real controls: kept in the DOM for the modules, out of sight. -->
                  <input :id="'cityLayer_' + l.id + '_enabled'" v-model="l.enabled" type="checkbox" class="vh" tabindex="-1" aria-hidden="true"
                         :data-auto="l.auto ? '1' : null">
                  <select :id="'cityLayer_' + l.id + '_mode'" v-model="l.mode" class="vh" tabindex="-1" aria-hidden="true">
                    <option v-for="m in l.modes" :key="m" :value="m">{{ m }}</option>
                  </select>
                </div>
                <!-- Cut-in trails set the same value with the Groove depth slider below. -->
                <div class="grow" :class="{ vh: isTrailCut(l) }">
                  <label :for="'cityLayer_' + l.id + '_value'" class="mname">Amount</label>
                  <span>
                    <input :id="'cityLayer_' + l.id + '_value'" v-model.number="l.value" type="number"
                           :disabled="!l.enabled && !l.auto" :min="isTrailCut(l) ? TRAIL_CUT_MIN : 0"
                           :max="isTrailCut(l) ? TRAIL_CUT_MAX : undefined" step="0.1" class="ctrl-input-sm mnum">
                    <span class="mhint">{{ l.mode === 'extrude' ? '× height' : 'mm' }}</span>
                  </span>
                </div>
                <!-- Cut-in trails: depth of the groove (the hidden Amount input holds the same value). -->
                <div v-if="isTrailCut(l)" class="mctl">
                  <div class="mlbl"><label for="cityLayer_trails_depth">Groove depth</label>
                    <span class="mval">{{ Number(l.value).toFixed(1) }} mm</span></div>
                  <input id="cityLayer_trails_depth" v-model.number="l.value" type="range" class="mrange"
                         :min="TRAIL_CUT_MIN" :max="TRAIL_CUT_MAX" step="0.1" aria-label="Trail groove depth in millimetres"
                         @change="_emitChange('cityLayer_trails_value')">
                  <div class="mhint">Cut into the ground so the trail shows on the print. Trees are cleared over it.</div>
                </div>
                <template v-if="l.id === 'buildings'">
                  <div v-for="s in subLayers" :key="s.id" class="grow">
                    <label :for="'cityLayer_' + s.id + '_enabled'" class="mname">{{ s.label }}</label>
                    <span class="msub">
                      <input :id="'cityLayer_' + s.id + '_value'" v-model.number="s.value" type="number"
                             :disabled="!s.enabled" min="0" step="0.1" class="ctrl-input-sm mnum"
                             :aria-label="s.label + ' amount (× height)'">
                      <input :id="'cityLayer_' + s.id + '_enabled'" v-model="s.enabled" type="checkbox"
                             class="mswitch" role="switch">
                      <select :id="'cityLayer_' + s.id + '_mode'" v-model="s.mode" class="vh" tabindex="-1" aria-hidden="true">
                        <option v-for="m in s.modes" :key="m" :value="m">{{ m }}</option>
                      </select>
                    </span>
                  </div>
                  <!-- Regions over 10 km across load the coarse tier; this picks its smallest building. -->
                  <div class="grow">
                    <label for="cityCoarseBuildings" class="mname">Small buildings</label>
                    <select id="cityCoarseBuildings" v-model="coarseBuildings" class="ctrl-input-sm"
                            aria-label="Small buildings in regions over 10 km across" @change="onCoarseBuildings">
                      <option value="print">By print size</option>
                      <option value="large">Large only</option>
                    </select>
                  </div>
                  <div class="mhint">For regions over 10 km across, which load coarse city data. By print size keeps
                    buildings at least 1 mm wide on the print; Large only keeps footprints of 1,200 m² and up.</div>
                </template>
              </div>
            </section>

            <!-- ═══ DOWNLOAD ═══ -->
            <section v-show="panelMode !== 'print'" class="mcard">
              <div class="mcap">Download</div>
              <div v-if="isCity" class="mhint" style="margin-bottom:10px;">Terrain with buildings, roads and water:
                a .zip with one STL and a 3MF with a part per layer{{ splitOn ? ', plus the puzzle pieces' : '' }}.</div>
              <div v-else class="mseg" role="radiogroup" aria-label="File format">
                <button v-for="f in FORMATS" :key="f.id" type="button" role="radio"
                        :aria-checked="format === f.id" :class="{ on: format === f.id }"
                        :title="f.title" @click="format = f.id">{{ f.label }}</button>
              </div>
              <div class="mhint" style="margin-bottom:10px;">Each download includes a .json recipe (region, cut, settings).</div>
              <button id="modelDownloadBtn" type="button" class="btn btn-primary mdownload" @click="download">
                ⬇ {{ downloadLabel }}
              </button>
              <RecipeImport />
              <!-- The per-format buttons the export modules wire by id; the button above clicks the
                   matching one, so enabling, progress and errors stay in export-handlers.js. -->
              <div hidden>
                <button id="downloadSTLBtn" type="button">STL</button>
                <button id="downloadOBJBtn" type="button">OBJ</button>
                <button id="download3MFBtn" type="button">3MF</button>
                <button id="exportCityBtn" type="button">City model</button>
                <button id="exportPuzzle3MFBtn" type="button">Puzzle</button>
              </div>
              <!-- "Check before printing": size vs bed, pieces, filament, time, warnings -->
              <PreflightPanel :form-tick="formTick" />
            </section>

            <!-- ═══ MORE ═══ -->
            <!-- One row per optional section; the open one shows right under its row (v-show, so every
                 id stays in the DOM). One open at a time: stores/uiMode.ts::openOnly. -->
            <section v-show="panelMode === 'model'" class="mcard mgroup">
              <div class="mcap">More</div>

              <button type="button" class="grow grow-btn" :aria-expanded="ui.shows('vertical')" @click="toggleMore('vertical')">
                <span class="lbl"><span class="ic">↕</span><span class="mname">Vertical &amp; surface</span></span>
                <span class="chev">{{ ui.shows('vertical') ? '⌄' : '›' }}</span>
              </button>
              <div v-show="ui.shows('vertical')" class="msection">
                <div class="param-grid">
                  <label for="mmPerPixel" title="Horizontal scale: millimetres per DEM pixel. Max size above sets it.">Resolution (mm/px)</label>
                  <!-- Ranges come from FIELD_RANGE, which the Max size and Height sliders share. -->
                  <input type="number" id="mmPerPixel" value="1.0" :min="FIELD_RANGE.mmPerPx.min" :max="FIELD_RANGE.mmPerPx.max" step="0.01" class="ctrl-input-sm">

                  <label for="exportExaggeration" title="Vertical exaggeration multiplier (1 = true scale). Height above sets it.">Exaggeration</label>
                  <input type="number" id="exportExaggeration" value="1.0" :step="FIELD_RANGE.exaggeration.step" :min="FIELD_RANGE.exaggeration.min" :max="FIELD_RANGE.exaggeration.max" class="ctrl-input-sm">

                  <label for="exportModelHeight" title="Relief height in mm when the vertical scale is Fit (and Auto on regions over 20 km diagonal).">Fit height (mm)</label>
                  <input type="number" id="exportModelHeight" value="20" :min="FIELD_RANGE.fitHeight.min" :max="FIELD_RANGE.fitHeight.max" :step="FIELD_RANGE.fitHeight.step" class="ctrl-input-sm">

                  <label for="exportZMode" title="Auto: true scale x exaggeration when the region diagonal is under 20 km (buildings and terrain share it), otherwise the relief is fitted to Fit height.">Vertical</label>
                  <select id="exportZMode" class="ctrl-input-sm" style="width:auto;">
                    <option value="auto" selected>Auto</option>
                    <option value="true">True scale × exag.</option>
                    <option value="fit">Fit to height</option>
                  </select>

                  <label for="exportMedian" title="Median filter on the DEM: removes the blocky steps of an upsampled DEM.">Smoothing</label>
                  <select id="exportMedian" class="ctrl-input-sm" style="width:auto;">
                    <option value="0">Off</option>
                    <option value="3" selected>3×3 median</option>
                    <option value="5">5×5 median</option>
                  </select>
                </div>
                <div class="mchecks">
                  <label title="Clamp all ocean surfaces to z=0 (prevents deep-trench artefacts).">
                    <input type="checkbox" id="exportSeaLevelCap"> Sea-level cap
                  </label>
                  <label title="Render the full solid mesh (walls + floor) — matches what export will produce. Slower.">
                    <input type="checkbox" id="viewerSolidPreview" checked> Solid mesh
                  </label>
                </div>
                <!-- Footprint / scale / peak / bed-fit readouts and the bed optimizer, written
                     by dem-main.js (updatePrintDimensions). -->
                <div id="printDimensions" class="print-dimensions-panel hidden">
                  <div class="dim-row"><span class="dim-label">Real area:</span><span id="dimRealArea">—</span></div>
                  <div class="dim-row"><span class="dim-label">Footprint:</span><span id="dimFootprint">—</span></div>
                  <div class="dim-row"><span class="dim-label">Scale:</span><span id="dimScale">—</span></div>
                  <div class="dim-row"><span class="dim-label">Peak height:</span><span id="dimHeight">—</span></div>
                  <div class="dim-row" id="dimBedFitRow"><span class="dim-label">Bed fit:</span><span id="dimBedFitText">—</span></div>
                  <div id="bedOptimizerResult" class="mhint"></div>
                </div>
              </div>

              <button type="button" class="grow grow-btn" :aria-expanded="ui.shows('engraving')" @click="toggleMore('engraving')">
                <span class="lbl"><span class="ic">🖋</span><span class="mname">Engraving &amp; contours</span></span>
                <span class="chev">{{ ui.shows('engraving') ? '⌄' : '›' }}</span>
              </button>
              <div v-show="ui.shows('engraving')" class="msection">
                <div class="mchecks">
                  <label title="Engrave region name into the base.">
                    <input type="checkbox" id="exportEngraveLabel"> Engrave label
                  </label>
                  <label title="Add topo contour lines engraved into model.">
                    <input type="checkbox" id="exportContours"> Contours
                  </label>
                </div>
                <div id="exportLabelTextRow" style="display:none;margin-top:6px;">
                  <input type="text" id="exportLabelText" aria-label="Label text" placeholder="Label text (blank = region name)" class="ctrl-input" style="width:100%;box-sizing:border-box;">
                </div>
                <div id="exportContoursParams" style="display:none;margin-top:6px;">
                  <div class="param-grid">
                    <label for="exportContourInterval" title="Contour interval in metres.">Interval (m)</label>
                    <select id="exportContourInterval" class="ctrl-input-sm" style="width:auto;">
                      <option value="50">50 m</option>
                      <option value="100" selected>100 m</option>
                      <option value="250">250 m</option>
                      <option value="500">500 m</option>
                      <option value="1000">1000 m</option>
                    </select>
                    <label for="exportContourStyle" title="Raised or engraved contours.">Style</label>
                    <select id="exportContourStyle" class="ctrl-input-sm" style="width:auto;">
                      <option value="engraved" selected>Engraved</option>
                      <option value="raised">Raised</option>
                    </select>
                  </div>
                </div>
              </div>

              <button type="button" class="grow grow-btn" :aria-expanded="ui.shows('crossSection')" @click="toggleMore('crossSection')">
                <span class="lbl"><span class="ic">✂️</span><span class="mname">Cross-section</span></span>
                <span class="chev">{{ ui.shows('crossSection') ? '⌄' : '›' }}</span>
              </button>
              <div v-show="ui.shows('crossSection')" class="msection" id="crossSectionSection">
                <div class="param-group">
                  <label for="crossSectionAxis" title="Cut along a latitude or longitude line">Cut along:</label>
                  <select id="crossSectionAxis">
                    <option value="lat">Latitude (horizontal)</option>
                    <option value="lon">Longitude (vertical)</option>
                  </select>
                </div>
                <div class="param-group">
                  <label for="crossSectionValue" title="Exact coordinate value for the cut">Cut at:</label>
                  <input type="number" id="crossSectionValue" step="0.0001" placeholder="e.g. 40.7128" style="width:120px;">
                  <button id="crossSectionMidBtn" type="button" class="btn btn-xs" style="margin-left:4px;"
                          title="Cut through the middle of the region">Mid</button>
                </div>
                <div class="param-group">
                  <label for="crossSectionThickness" title="Thickness of the slab in mm">Slab depth (mm):</label>
                  <input type="number" id="crossSectionThickness" value="5" min="2" max="20" step="1" style="width:60px;">
                </div>
                <button id="downloadCrossSectionBtn" type="button" class="btn btn-secondary btn-sm" style="margin-top:6px;">
                  ✂️ Download cross-section STL
                </button>
                <div id="crossSectionStatus" class="mhint"></div>
              </div>

              <button type="button" class="grow grow-btn" :aria-expanded="ui.shows('modelScore')" @click="toggleMore('modelScore')">
                <span class="lbl"><span class="ic">📏</span><span class="mname">Model score</span></span>
                <span class="chev">{{ ui.shows('modelScore') ? '⌄' : '›' }}</span>
              </button>
              <div v-show="ui.shows('modelScore')" class="msection">
                <ModelScorePanel />
              </div>

              <button type="button" class="grow grow-btn" :aria-expanded="ui.shows('viewer')" @click="toggleMore('viewer')">
                <span class="lbl"><span class="ic">👁</span><span class="mname">3D view</span></span>
                <span class="chev">{{ ui.shows('viewer') ? '⌄' : '›' }}</span>
              </button>
              <div v-show="ui.shows('viewer')" class="msection">
                <div class="param-grid">
                  <label for="viewerColormap">Colours</label>
                  <select id="viewerColormap" v-model="viewerCmap" class="ctrl-input-sm" style="width:auto;">
                    <option value="terrain" selected>Terrain</option>
                    <option value="viridis">Viridis</option>
                    <option value="gray">Gray</option>
                    <option value="satellite">Satellite image</option>
                    <option value="none">Layers (one colour each)</option>
                  </select>
                </div>
                <!-- Only for the Satellite image colour (F-VIEW-SATPARTS): off keeps buildings in their own colour. -->
                <div v-if="viewerCmap === 'satellite'" class="msat">
                  <div class="mrow mswitch-row">
                    <div><div class="mname">Satellite image on roofs</div>
                      <div class="mhint">Off: buildings keep their own colour</div></div>
                    <input type="checkbox" id="viewerSatRoofs" class="mswitch" role="switch" aria-label="Satellite image on roofs"
                           :checked="store.viewerSatRoofs" @change="onSatRoofs">
                  </div>
                  <div class="mhint msat-note">Roofs in a satellite image lean and carry shadows, so they look smeared.</div>
                </div>
                <div class="mchecks">
                  <label title="Overlay mesh wireframe"><input type="checkbox" id="viewerWireframe"> Wireframe</label>
                  <label title="Show vertex normals debug material"><input type="checkbox" id="viewerNormals"> Normals</label>
                  <label><input type="checkbox" id="viewerAutoRotate"> Auto-rotate</label>
                  <button id="viewerResetCamera" type="button" class="btn btn-secondary btn-sm">Reset view</button>
                </div>
              </div>
            </section>
          </div><!-- /dem-controls-inner -->
        </div><!-- /dem-controls -->

      </div><!-- /modelRightPanel -->
    </div><!-- /model-layout -->
  </div><!-- /modelContainer -->
</template>
<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import PreflightPanel from './PreflightPanel.vue';
import BuildingHeightsCard from './BuildingHeightsCard.vue';
import ViewerHeights from './ViewerHeights.vue';
import CutCard from './CutCard.vue';
import RecipeImport from './RecipeImport.vue';
import { useAppStore } from '../../stores/app';
import { useUiModeStore, type UiTool } from '../../stores/uiMode';
import { activeCut, cutPrintMm, cutScaleNote, normalizeCuts, regionBox } from '../../../modules/export/cut-state.js';
import { guideHref } from '../../../modules/ui/guide-links.js';
import {
  el as _el, val as _val, num, checked as _checked, setField as _setField, setChecked as _setChecked,
} from '../../dom-fields';
import { colorbarTicks, rampToCss } from '../../../modules/export/colorbar-utils.js';
import { COLOR_MODES, formatFilament, formatPrintTime, layerText, parseGcode } from '../../../modules/export/gcode-view.js';
import { gridOf, piecesStale as piecesStaleCheck, sizeText as pieceSizeText } from '../../../modules/export/pieces-utils.js';
import {
  BED_PRESETS, DEFAULT_BED, PRINT_BED, bboxDiagonalKm, bedLabel, defaultPieceMm, fillBedMmPerPx, formatGroundLength, modelScale,
  parseBedSize, piecesNeeded,
} from '../../../modules/export/print-scale.js';

// City SOP step 5 covers the model settings and step 6 the download.
const guideLink = guideHref('city-stl-and-puzzle-sop', 'step-5');
const store = useAppStore();
const ui = useUiModeStore();

// ── Empty state ──────────────────────────────────────────────────────────────
// The overlay is hidden by export-handlers.js:_setExportButtonsEnabled once a
// mesh exists; while it shows, say why: no DEM yet, mesh on its way, or failed.
const emptyState = computed(() => {
  const dem = store.lastDemData as { values?: ArrayLike<number> } | null;
  if (!dem?.values?.length) {
    return store.selectedRegion
      ? { icon: '⏳', text: 'Loading the terrain…' }
      : { icon: '🗺️', text: 'Pick a region in Explore to see it in 3D' };
  }
  if (store.modelPreviewState === 'error') return { icon: '⚠️', text: 'Mesh build failed — see the status line below' };
  return { icon: '⏳', text: 'Building mesh…' };
});

// ── Form readouts (scale, bed fit) ───────────────────────────────────────────
// Extrude inputs are plain DOM controls read by the vanilla modules; formTick
// makes these computeds re-read them after any input/change inside the view.
const formTick = ref(0);
/** A select fires `input` then `change`; a re-render between them puts every
 *  :value / v-model select back to its old value before `change` reads it, so no
 *  dropdown in this view could be changed by hand (Height ramp, Print profile,
 *  Colour by). Selects bump formTick on `change` only. */
function onFormInput(e: Event) {
  if (e.target instanceof HTMLSelectElement) return;
  formTick.value++;
}
/** A positive number from a control, else `fallback`. */
function _num(id: string, fallback: number): number {
  const v = num(id, NaN);
  return v > 0 ? v : fallback;
}
function _bed() {
  return parseBedSize(_val('bedSizeSelect'), _val('bedCustomW'), _val('bedCustomH'));
}

const dem = computed(() => store.lastDemData as
  { width?: number; height?: number; vmin?: number; vmax?: number; values?: ArrayLike<number> } | null);
const demCols = computed(() => dem.value?.width || 0);
const bbox = computed(() => (store.currentDemBbox || store.selectedRegion) as
  { north: number; south: number; east: number; west: number } | null);

const scale = computed(() => {
  void formTick.value;
  void store.modelPreviewState;
  const d = dem.value;
  if (!d?.width || !d?.height || !bbox.value) return null;
  return modelScale({
    bbox: bbox.value, cols: d.width, rows: d.height,
    mmPerPx: _num('mmPerPixel', 1),
    zMode: (_val('exportZMode') || 'auto') as 'auto' | 'true' | 'fit',
    exaggeration: _num('exportExaggeration', 1),
    fitHeightMm: _num('exportModelHeight', 20),
    elevMin: d.vmin ?? 0,
    elevMax: d.vmax ?? 0,
  });
});

const scaleText = computed(() => {
  const s = scale.value;
  if (!s) return '';
  return `1 mm = ${formatGroundLength(s.mPerMm)} · scale 1 : ${s.scaleDenominator.toLocaleString()}`;
});

// F-CUT: the active cut, and its printed size at the whole region's scale (null = whole region).
const activeCutItem = computed(() => activeCut(normalizeCuts(store.cuts)));
const cutPrint = computed(() => {
  const c = activeCutItem.value;
  const s = scale.value;
  const r = regionBox();
  if (!c || !s || !r) return null;
  return cutPrintMm(s.widthMm, s.depthMm, r, c.shape);
});
// Printed size card note: the scale, and for a cut that it matches the full print.
const printedNote = computed(() => {
  const s = scale.value;
  if (activeCutItem.value && cutPrint.value && s) {
    return cutScaleNote({ wholeWidthMm: s.widthMm, wholeDepthMm: s.depthMm, mPerMm: s.mPerMm });
  }
  return scaleText.value;
});

const bedFit = computed(() => {
  void formTick.value;
  const s = scale.value;
  if (!s) return null;
  const bed = _bed();
  const pieceMm = _num('cityPieceMm', defaultPieceMm(bed));
  // F-CUT: with a cut active the print is that piece of the whole region, at the same scale.
  const p = cutPrint.value ?? { widthMm: s.widthMm, depthMm: s.depthMm };
  const fit = piecesNeeded(p.widthMm, p.depthMm, bed, pieceMm);
  return { ...fit, bed, pieceMm, widthMm: p.widthMm, depthMm: p.depthMm };
});

const bedName = computed(() => {
  void formTick.value;
  const sel = _el('bedSizeSelect') as HTMLSelectElement | null;
  const b = _bed();
  return sel?.value === 'custom' ? `${b.w} × ${b.h} mm` : (sel?.selectedOptions[0]?.text || '');
});

// "3 × 3" grid of the pieces: the terrain grid inputs, or what the city piece size works out to.
const gridText = computed(() => {
  void formTick.value;
  const f = bedFit.value;
  if (!isCity.value) return `${_val('splitCols') || 3} × ${_val('splitRows') || 3}`;
  return f ? `${f.cols} × ${f.rows}` : '';
});

// Printed size card: "180 × 144 × 26 mm". Width/depth follow the inputs live (DEM
// cols/rows × mm/px); the height is the last preview's z_max (model-viewer.js stores it
// as generatedModelData.zMaxMm).
const sizeText = computed(() => {
  const f = bedFit.value;
  if (!f) return '';
  const gm = store.generatedModelData as { zMaxMm?: number } | null;
  const h = Number.isFinite(gm?.zMaxMm) ? ` × ${Math.round(gm!.zMaxMm as number)}` : '';
  return `${Math.round(f.widthMm)} × ${Math.round(f.depthMm)}${h} mm`;
});

// Ranges of the Vertical & surface fields. The Width and Height sliders write those
// fields, so they use the same ranges: a slider narrower than its field could not
// show (and snapped back on touch) a value the field accepts.
const FIELD_RANGE = {
  mmPerPx: { min: 0.05, max: 20 },
  exaggeration: { min: 0.1, max: 10, step: 0.1 },
  fitHeight: { min: 1, max: 200, step: 1 },
} as const;
// Defaults shared with the server (app/server/core/export/export_params.py::ExportContext).
const DEFAULT_FIT_HEIGHT_MM = 20;
const DEFAULT_BASE_MM = 5;

// ── Max size: the longest side, width or depth (writes mm/px) ────────────────
// The user asked for the size control to mean the largest dimension, typed or slid
// (2026-12-01): a tall region set by width alone came out deeper than expected.
const longestMm = computed(() => Math.max(scale.value?.widthMm ?? 0, scale.value?.depthMm ?? 0));
const widthDraft = ref<number | null>(null);
const widthMm = computed(() => widthDraft.value ?? longestMm.value);
// mm of longest side per mm/px: both sides are linear in mm/px.
const longestPerMmPx = computed(() => {
  const mmPx = _num('mmPerPixel', 1);
  return mmPx > 0 ? longestMm.value / mmPx : 0;
});
// The smallest model the mm/px field allows.
const widthMin = computed(() => Math.max(1, Math.ceil(FIELD_RANGE.mmPerPx.min * longestPerMmPx.value)));
const widthMax = computed(() => {
  const b = _bed();
  return Math.max(4 * Math.max(b.w, b.h), Math.ceil(longestMm.value));
});
// Slider snap points: whole beds (1x, 2x, 3x... the longest bed side) are where the piece
// count changes, so the slider sticks to them; elsewhere it moves in 10 mm steps.
const widthTicks = computed(() => {
  const side = Math.max(_bed().w, _bed().h);
  const ticks: number[] = [];
  for (let k = 1; side > 0 && k * side <= widthMax.value; k++) {
    if (k * side >= widthMin.value) ticks.push(k * side);
  }
  return ticks;
});
function snapWidth(v: number): number {
  const near = widthTicks.value.find(t => Math.abs(t - v) <= 0.02 * (widthMax.value - widthMin.value));
  if (near != null) return near;
  return Math.min(widthMax.value, Math.max(widthMin.value, Math.round(v / 10) * 10));
}
function onWidthInput(e: Event) {
  const el = e.target as HTMLInputElement;
  const v = snapWidth(Number(el.value));
  el.value = String(v);
  widthDraft.value = v;
}
// Typing: keep the typed number as the draft. Vue rewrites an input's value on every
// re-render, so without a draft any re-render mid-typing (e.g. "Saving…") put the old size back.
function onWidthType(e: Event) {
  const v = Number((e.target as HTMLInputElement).value);
  widthDraft.value = Number.isFinite(v) && v > 0 ? v : widthDraft.value;
}
function onWidthChange(e: Event) {
  const el = e.target as HTMLInputElement;
  const size = el.type === 'range' ? snapWidth(Number(el.value)) : Number(el.value);
  widthDraft.value = null;
  const k = longestPerMmPx.value;
  if (!(k > 0) || !(size > 0)) return;
  const mmPx = Math.min(FIELD_RANGE.mmPerPx.max, Math.max(FIELD_RANGE.mmPerPx.min, size / k));
  _setField('mmPerPixel', String(Math.round(mmPx * 10000) / 10000));
}
function fillBed() {
  const d = dem.value;
  if (!d?.width || !d?.height) return;
  const mm = fillBedMmPerPx(d.width, d.height, _bed());
  if (mm > 0) _setField('mmPerPixel', String(mm));
}

// ── Height (exaggeration, or relief height when fitting) ─────────────────────
const fitting = computed(() => scale.value?.zMode === 'fit');
const heightDraft = ref<number | null>(null);
const heightRange = computed(() => (fitting.value
  ? { ...FIELD_RANGE.fitHeight, title: 'Height of the relief (highest minus lowest point) in mm' }
  : { ...FIELD_RANGE.exaggeration, title: 'Vertical exaggeration: 1 = true scale' }));
const heightValue = computed(() => {
  void formTick.value;
  return fitting.value ? _num('exportModelHeight', DEFAULT_FIT_HEIGHT_MM) : _num('exportExaggeration', 1);
});
const heightText = computed(() => {
  const v = heightDraft.value ?? heightValue.value;
  if (fitting.value) return `${Math.round(v)} mm of relief`;
  return Math.abs(v - 1) < 0.05 ? 'true scale ×1.0' : `×${v.toFixed(1)}`;
});
function onHeightChange(e: Event) {
  const v = (e.target as HTMLInputElement).value;
  heightDraft.value = null;
  _setField(fitting.value ? 'exportModelHeight' : 'exportExaggeration', v);
}

const baseText = computed(() => {
  void formTick.value;
  return `${parseFloat(_val('exportBaseHeight') ?? String(DEFAULT_BASE_MM))} mm`;
});

function resetModel() {
  _setField('mmPerPixel', '1');
  _setField(fitting.value ? 'exportModelHeight' : 'exportExaggeration',
    fitting.value ? String(DEFAULT_FIT_HEIGHT_MM) : '1');
  _setField('exportBaseHeight', String(DEFAULT_BASE_MM));
}

// ── Split into pieces ────────────────────────────────────────────────────────
// A city-sized box (≤ CITY_COARSE_MAX_DIAG_KM, 25 km) downloads the City model, whose
// puzzle is #cityPuzzleEnabled; anything larger is terrain, whose puzzle is #puzzleEnabled.
const isCity = computed(() => {
  const b = bbox.value;
  if (!b) return false;
  return bboxDiagonalKm(b) <= ((window as any).CITY_COARSE_MAX_DIAG_KM ?? 25);
});
const splitOn = computed(() => {
  void formTick.value;
  return _checked(isCity.value ? 'cityPuzzleEnabled' : 'puzzleEnabled');
});
/** Split on or off: drives the hidden puzzle checkbox; terrain also picks the bed-fit grid. */
function setSplit(on: boolean) {
  _setChecked(isCity.value ? 'cityPuzzleEnabled' : 'puzzleEnabled', on);
  if (on && !isCity.value) useBedGrid();
  formTick.value++;
}
function onSplitToggle(e: Event) {
  setSplit((e.target as HTMLInputElement).checked);
}
// Joints drill-in of the Pieces card.
const jointsOpen = ref(false);
const jointSummary = computed(() => {
  void formTick.value;
  const sel = _el('splitKnobShape') as HTMLSelectElement | null;
  const shape = (sel?.selectedOptions[0]?.text || 'Notched').replace(/\s*\(.*\)/, '');
  const tabs = knobShapeVal.value === 'notched' ? ` · ${tabsVal.value} tab${tabsVal.value === 1 ? '' : 's'}` : '';
  return `${shape} · ${_val('splitClearance') || '0.45'} mm${tabs}`;
});
const knobShapeVal = computed(() => { void formTick.value; return _val('splitKnobShape') || 'notched'; });
const tabsVal = computed(() => { void formTick.value; return parseInt(_val('splitTabsPerEdge'), 10) === 1 ? 1 : 2; });
/** Segmented Tabs per edge: sets the hidden #splitTabsPerEdge and fires change so the preview redraws. */
function setTabs(n: number) {
  const el = _el('splitTabsPerEdge') as HTMLInputElement | null;
  if (!el) return;
  el.value = String(n);
  el.dispatchEvent(new Event('change', { bubbles: true }));
}

const CUT_VIEWS = [
  { id: 'hidden', label: 'Hide', title: 'No cut lines in the preview' },
  { id: 'show', label: 'Show', title: 'Show where the pieces are cut; dragging only turns the view' },
  { id: 'edit', label: 'Move', title: 'Show the cuts and drag one to move it' },
] as const;
function setCutView(v: 'hidden' | 'show' | 'edit') {
  store.cutView = v;
  (window as any).updatePuzzlePreview?.();
}

function useBedGrid() {
  const f = bedFit.value;
  if (!f) return;
  _setField('splitCols', String(f.cols));
  _setField('splitRows', String(f.rows));
  (window as any).updatePuzzlePreview?.();
}

// ── Download ─────────────────────────────────────────────────────────────────
const FORMATS = [
  { id: '3mf', label: '3MF', title: '3MF: one file, opens in every slicer', btn: 'download3MFBtn' },
  { id: 'stl', label: 'STL', title: 'STL: the classic mesh format', btn: 'downloadSTLBtn' },
  { id: 'obj', label: 'OBJ', title: 'OBJ: mesh for 3D tools', btn: 'downloadOBJBtn' },
] as const;
const format = ref<'3mf' | 'stl' | 'obj'>('3mf');
const downloadLabel = computed(() => {
  if (isCity.value) return splitOn.value ? 'Download model + pieces (.zip)' : 'Download model (.zip)';
  if (splitOn.value) return 'Download puzzle (.zip)';
  return `Download ${format.value.toUpperCase()}`;
});
function download() {
  const id = isCity.value ? 'exportCityBtn'
    : splitOn.value ? 'exportPuzzle3MFBtn'
      : FORMATS.find((f) => f.id === format.value)!.btn;
  (_el(id) as HTMLButtonElement | null)?.click();
}

// ── Printer bed ──────────────────────────────────────────────────────────────
// The printer is the viewer's, not the region's: remembered in this browser.
const BED_KEY = 'map2stl_bed';
// The bed sets the default City Model piece size (shorter side less 10 mm)
// until the user types their own; after that a bed change leaves it alone.
const pieceTouched = ref(false);
// The select's value as Vue state; #bedCustomRow is shown from it (v-show).
const bedValue = ref(DEFAULT_BED);
function onPieceInput(e: Event) {
  if (e.isTrusted) pieceTouched.value = true;
}
// 3D view: the Colours choice shows the "Satellite image on roofs" switch under it.
const viewerCmap = ref('terrain');
function onSatRoofs(e: Event) {
  (window as any).setViewerSatRoofs?.((e.target as HTMLInputElement).checked);
}

// ── Model | Pieces | Print views (F-VIEWMODES, phase A: Model) ───────────────────
// Local state; #modelContainer carries it as data-view-mode. The Model toolbar drives the real
// #viewerColormap / #viewerWireframe controls (More › 3D view) and fires bubbling `change`
// events, so the existing listeners run and both places stay in step.
const VIEW_MODES = [
  { id: 'model', label: 'Model' }, { id: 'pieces', label: 'Pieces' }, { id: 'print', label: 'Print' },
] as const;
const viewMode = ref<'model' | 'pieces' | 'print'>('model');
watch(viewMode, (m) => _el('modelContainer')?.setAttribute('data-view-mode', m), { immediate: false });
onMounted(() => _el('modelContainer')?.setAttribute('data-view-mode', viewMode.value));
const hasMesh = computed(() => store.modelPreviewState === 'ready');
/* Which cards the side panel shows: no mesh yet means the Model panel. */
const panelMode = computed(() => (hasMesh.value ? viewMode.value : 'model'));
/* A finished, current slice: shows the Result card and the floating layer bar and colours. */
const showSlice = computed(() => !!slice.value && !sliceRunning.value && !sliceStale.value);

// ── Pieces view (F-VIEWMODES phase B) ─────────────────────────────────────────
// Split now runs window.runSplitForView() (export-handlers.js: the Download button's job); the
// viewer (model-viewer.js showPieces and friends) draws the pieces, this card and list drive it.
interface PieceRow { key: string; color: string; sizeText: string }
const pieces = ref<PieceRow[]>([]);
const loadedKey = ref('');           // body hash the pieces were built from
const currentKey = ref('');          // body hash the Download button would send now
const splitRunning = ref(false);
const splitPct = ref(0);
const splitMsg = ref('');
const splitError = ref('');
const splitSeconds = ref(0);
const selectedPiece = ref<string | null>(null);
const isolated = ref(false);
const explodeMm = ref(0);
const pieceShown = ref<Record<string, boolean>>({});
const piecesStale = computed(() => piecesStaleCheck(loadedKey.value, currentKey.value));
const gridLabel = computed(() => {
  const { cols, rows } = gridOf(pieces.value.map((p) => p.key));
  return cols && rows ? `${cols} × ${rows}` : `${pieces.value.length}`;
});
const _w = window as any;
function refreshCurrentKey() {
  if (pieces.value.length) currentKey.value = _w.splitBodyKey?.() ?? '';
}
function splitNow() {
  splitError.value = '';
  splitRunning.value = true;
  splitPct.value = 0;
  splitMsg.value = 'Starting…';
  _w.runSplitForView?.();
}
function cancelSplit() { _w.cancelSplitForView?.(); }
// Print needs the split job's files. Opening Print only looks for an existing result; the job
// (about a minute when cold) starts from the "Prepare print pieces" button in the Print card.
watch([viewMode, hasMesh], () => { refreshSplitTask(); });
function onSplitProgress(e: Event) {
  const d = (e as CustomEvent).detail;
  splitPct.value = Math.round(d.pct ?? 0);
  splitMsg.value = d.message ?? '';
}
function onSplitLoaded(e: Event) {
  const d = (e as CustomEvent).detail;
  pieces.value = (d.pieces || []).map((p: any) => ({ key: p.key, color: p.color, sizeText: pieceSizeText(p.size) }));
  pieceShown.value = Object.fromEntries(pieces.value.map((p) => [p.key, true]));
  loadedKey.value = d.bodyKey;
  currentKey.value = d.bodyKey;
  splitSeconds.value = Math.round((d.ms || 0) / 100) / 10;
  selectedPiece.value = null;
  isolated.value = false;
  splitRunning.value = false;
  _w.setPiecesExplode?.(explodeMm.value);
  syncPiecesMode();
}
function onSplitFailed(e: Event) {
  splitRunning.value = false;
  const m = (e as CustomEvent).detail?.message;
  splitError.value = m && m !== 'Cancelled' ? m : '';
}
function onPiecesSelected(e: Event) {
  selectedPiece.value = (e as CustomEvent).detail?.key ?? null;
  if (!selectedPiece.value && isolated.value) toggleIsolate();
}
function pickPiece(key: string) {
  selectedPiece.value = selectedPiece.value === key ? null : key;
  _w.selectPiece?.(selectedPiece.value);
}
function onPieceSwitch(key: string, e: Event) {
  const on = (e.target as HTMLInputElement).checked;
  pieceShown.value = { ...pieceShown.value, [key]: on };
  _w.setPieceVisible?.(key, on);
}
function setAllPieces(on: boolean) {
  pieceShown.value = Object.fromEntries(pieces.value.map((p) => [p.key, on]));
  pieces.value.forEach((p) => _w.setPieceVisible?.(p.key, on));
}
function onExplode(e: Event) {
  explodeMm.value = Number((e.target as HTMLInputElement).value);
  _w.setPiecesExplode?.(explodeMm.value);
}
function toggleIsolate() {
  isolated.value = !isolated.value;
  _w.isolatePiece?.(isolated.value ? selectedPiece.value : null);
}
/** Pieces are drawn in the Pieces view while there are some and Split is on; the model otherwise. */
function syncPiecesMode() {
  _w.setPiecesMode?.(viewMode.value === 'pieces' && splitOn.value && pieces.value.length > 0);
}
watch([viewMode, splitOn, () => pieces.value.length], syncPiecesMode);
watch([formTick, viewMode], refreshCurrentKey);
watch(() => store.modelPreviewState, (st) => {
  if (st !== 'idle') return;          // idle = the region changed: the viewer dropped its pieces
  pieces.value = []; loadedKey.value = ''; currentKey.value = ''; selectedPiece.value = null;
  isolated.value = false; splitRunning.value = false;
});
const _pieceEvents: [string, (e: Event) => void][] = [
  ['pieces-loaded', refreshSplitTask],
  ['pieces-progress', onSplitProgress], ['pieces-loaded', onSplitLoaded], ['pieces-failed', onSplitFailed],
  ['pieces-selected', onPiecesSelected], ['puzzle-edges-changed', refreshCurrentKey],
];
onMounted(() => _pieceEvents.forEach(([t, h]) => window.addEventListener(t, h)));
onBeforeUnmount(() => {
  _pieceEvents.forEach(([t, h]) => window.removeEventListener(t, h));
  _w.setPiecesMode?.(false);
  _sliceRun++;
  _w.setGcodeMode?.(false);
});

// ── Print view (F-VIEWMODES phase C) ──────────────────────────────────────────
// Slice runs POST /api/print/slice on the split task from the Pieces view, polls the job, then
// parses the gcode (gcode-view.js) and hands it to the viewer (window.showGcode). A result belongs
// to the task it was sliced from: when the split changes the drawn layers are dropped.
const PRINTER_NAME = bedLabel(PRINT_BED);
const splitTask = ref<{ taskId: string; bodyKey: string } | null>(null);
const printPiece = ref('');
const slice = ref<{ jobId: string; taskId: string; piece: string } | null>(null);
const sliceRunning = ref(false);
const slicePct = ref(0);
const sliceMsg = ref('');
const sliceError = ref('');
const sliceStats = ref<{ print_time_s?: number; filament_mm?: number; filament_g?: number } | null>(null);
const layerCount = ref(0);
const layerNo = ref(0);
const layerZs = ref<number[]>([]);
const travelOn = ref(false);
const colorBy = ref('type');
const legend = ref<any>(null);   // window.gcodeLegend(): line-type switches or a ramp with min / mid / max
const curaBusy = ref(false);
const curaNote = ref('');
const curaFailed = ref(false);
// Print profiles come from GET /api/print/profiles (slicer.py::PRINT_PROFILES); the choice is
// remembered in localStorage. The fallback list keeps the select usable if the request fails.
const PROFILE_KEY = 'map2stl.printProfile';
const printProfiles = ref<{ id: string; label: string; note?: string }[]>([
  { id: 'map_open', label: 'Map: fast, open back' }, { id: 'standard', label: 'Standard (Cura)' },
]);
const printProfile = ref<string>(localStorage.getItem(PROFILE_KEY) || '');
const profileNote = computed(() => printProfiles.value.find((p) => p.id === printProfile.value)?.note ?? '');
watch(printProfile, (v) => { if (v) localStorage.setItem(PROFILE_KEY, v); });
fetch('/api/print/profiles').then((r) => (r.ok ? r.json() : null)).then((j) => {
  if (!j?.profiles?.length) { if (!printProfile.value) printProfile.value = 'map_open'; return; }
  printProfiles.value = j.profiles;
  if (!j.profiles.some((p: { id: string }) => p.id === printProfile.value)) printProfile.value = j.default;
}).catch(() => { if (!printProfile.value) printProfile.value = 'map_open'; });
let _sliceRun = 0;                   // latest slice request; an older one stops when it sees it moved on

function refreshSplitTask() { splitTask.value = _w.splitTask?.() ?? null; }
/** The pieces to pick from, plus "Whole model" when it fits the bed or there is only one piece. */
const printOptions = computed(() => {
  const opts = pieces.value.map((p) => ({ value: p.key, label: `Piece ${p.key} · ${p.sizeText}` }));
  if (splitTask.value && (pieces.value.length <= 1 || bedFit.value?.fits)) {
    opts.unshift({ value: 'model', label: 'Whole model' });
  }
  return opts;
});
watch(printOptions, (o) => {
  if (!o.some((x) => x.value === printPiece.value)) printPiece.value = o[0]?.value ?? '';
}, { immediate: true });
const sliceStale = computed(() => !!slice.value && slice.value.taskId !== splitTask.value?.taskId);
const gcodeHref = computed(() => (slice.value ? `/api/print/gcode/${encodeURIComponent(slice.value.jobId)}?download=1` : '#'));
const statTime = computed(() => formatPrintTime(sliceStats.value?.print_time_s));
const statFilament = computed(() => formatFilament(sliceStats.value?.filament_mm, sliceStats.value?.filament_g));
const layerLabel = computed(() => layerText(layerNo.value, layerCount.value, layerZs.value[layerNo.value - 1]));

async function _json(r: Response) {
  try { return await r.json(); } catch { return null; }
}
function _apiError(r: Response, body: any, fallback: string) {
  if (r.status === 501) return 'Cura 5 is not installed on this PC';
  const e = body?.error ?? body?.detail;
  return typeof e === 'string' && e ? e : `${fallback} (HTTP ${r.status})`;
}
function dropGcode() {
  _sliceRun++;
  _w.setGcodeMode?.(false);
  _w.clearGcode?.();
  slice.value = null; sliceStats.value = null; layerCount.value = 0; layerNo.value = 0; layerZs.value = []; legend.value = null;
  sliceRunning.value = false; sliceError.value = ''; curaNote.value = '';
}
async function sliceNow() {
  const t = splitTask.value;
  if (!t || !printPiece.value || sliceRunning.value) return;
  const run = ++_sliceRun;
  const piece = printPiece.value;
  _w.clearGcode?.();
  slice.value = null; sliceStats.value = null; layerCount.value = 0; sliceError.value = ''; curaNote.value = '';
  sliceRunning.value = true; slicePct.value = 0; sliceMsg.value = 'Starting…';
  try {
    const r = await fetch('/api/print/slice', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ task_id: t.taskId, piece, profile: printProfile.value }),
    });
    const j = await _json(r);
    if (!r.ok || !j?.job_id) throw new Error(_apiError(r, j, 'Slice failed'));
    const jobId: string = j.job_id;
    for (;;) {
      await new Promise((res) => setTimeout(res, 1000));
      if (run !== _sliceRun) return;
      const sr = await fetch(`/api/print/status/${encodeURIComponent(jobId)}`);
      const st = await _json(sr);
      if (!sr.ok || !st) throw new Error(_apiError(sr, st, 'Status failed'));
      slicePct.value = Math.round(st.progress ?? 0);
      sliceMsg.value = st.message ?? '';
      if (st.status === 'error') throw new Error(st.error || 'Slicing failed');
      if (st.status === 'cancelled') throw new Error('Cancelled');
      if (st.status === 'complete' || st.done) {
        sliceMsg.value = 'Reading the G-code…';
        const gr = await fetch(`/api/print/gcode/${encodeURIComponent(jobId)}`);
        if (!gr.ok) throw new Error(_apiError(gr, await _json(gr), 'G-code download failed'));
        const text = await gr.text();
        if (run !== _sliceRun) return;
        const parsed = parseGcode(text);
        if (!parsed.layerCount) throw new Error('The G-code has no printed layers');
        layerZs.value = parsed.layers.map((l) => l.z);
        layerCount.value = _w.showGcode?.(parsed) ?? parsed.layerCount;
        layerNo.value = layerCount.value;
        sliceStats.value = st.stats ?? null;
        slice.value = { jobId, taskId: t.taskId, piece };
        _w.setGcodeTravel?.(travelOn.value);
        _w.setGcodeColorBy?.(colorBy.value);
        refreshLegend();
        break;
      }
    }
  } catch (e: any) {
    if (run === _sliceRun) sliceError.value = e?.message ?? String(e);
  } finally {
    if (run === _sliceRun) sliceRunning.value = false;
  }
}
function onLayer(e: Event) {
  layerNo.value = Number((e.target as HTMLInputElement).value);
  _w.setGcodeLayer?.(layerNo.value);
}
function refreshLegend() { legend.value = _w.gcodeLegend?.() ?? null; }
function onColorBy() {
  _w.setGcodeColorBy?.(colorBy.value);
  refreshLegend();
}
function onTypeVisible(name: string, e: Event) {
  _w.setGcodeTypeVisible?.(name, (e.target as HTMLInputElement).checked);
  refreshLegend();
}
function onTravel(e: Event) {
  travelOn.value = (e.target as HTMLInputElement).checked;
  _w.setGcodeTravel?.(travelOn.value);
}
async function openInCura() {
  const s = slice.value;
  if (!s || curaBusy.value) return;
  curaBusy.value = true; curaNote.value = ''; curaFailed.value = false;
  try {
    const r = await fetch('/api/print/open-in-cura', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ task_id: s.taskId, piece: s.piece }),
    });
    const j = await _json(r);
    if (!r.ok) throw new Error(_apiError(r, j, 'Could not open Cura'));
    curaNote.value = j?.path ? `Opened ${String(j.path).split(/[\\/]/).pop()} in Cura` : 'Opened in Cura';
  } catch (e: any) {
    curaFailed.value = true;
    curaNote.value = e?.message ?? String(e);
  } finally {
    curaBusy.value = false;
  }
}
/** The Print view draws the gcode while there is a fresh slice; otherwise the model or pieces. */
function syncGcodeMode() {
  _w.setGcodeMode?.(viewMode.value === 'print' && !!slice.value && !sliceStale.value && !sliceRunning.value);
}
watch([viewMode, slice, sliceStale, sliceRunning], syncGcodeMode);
watch([viewMode, formTick, () => pieces.value.length], refreshSplitTask, { immediate: true });
watch(sliceStale, (stale) => { if (stale) dropGcode(); });
watch(() => store.modelPreviewState, (st) => { if (st === 'idle') dropGcode(); });

const RAMPS = ['terrain', 'viridis', 'gray'];
const lastRamp = ref('terrain');
watch(viewerCmap, (c) => { if (RAMPS.includes(c)) lastRamp.value = c; }, { immediate: true });
const styleKind = computed(() => (RAMPS.includes(viewerCmap.value) ? 'height'
  : viewerCmap.value === 'satellite' ? 'satellite' : 'layers'));
function _setCmap(v: string) {
  const sel = _el('viewerColormap') as HTMLSelectElement | null;
  if (!sel || sel.value === v) return;
  sel.value = v;
  sel.dispatchEvent(new Event('change', { bubbles: true }));
}
function setStyle(k: 'height' | 'satellite' | 'layers') {
  _setCmap(k === 'height' ? lastRamp.value : k === 'satellite' ? 'satellite' : 'none');
}
// Read on `input` as well as guarded by onFormInput: see there.
function onRamp(e: Event) {
  lastRamp.value = (e.target as HTMLSelectElement).value;
  _setCmap(lastRamp.value);
}
// formTick bumps on every change inside the view, including the wireframe checkbox.
const wireOn = computed(() => { void formTick.value; return _checked('viewerWireframe'); });
function toggleWire() {
  const cb = _el('viewerWireframe') as HTMLInputElement | null;
  if (!cb) return;
  cb.checked = !cb.checked;
  cb.dispatchEvent(new Event('change', { bubbles: true }));
}

// Colour bar: ramp and mm range from window.viewerColorbar() (model-viewer.js), re-read when the
// viewer says it recoloured or rebuilt.
const colorbar = ref<{ css: string; ticks: string[] } | null>(null);
function refreshColorbar() {
  const d = (window as any).viewerColorbar?.();
  colorbar.value = d ? { css: rampToCss(d.ramp), ticks: colorbarTicks(d.minMm, d.maxMm, 5) } : null;
}
// Layers legend: window.viewerLayers() (model-viewer.js), re-read with the colour bar.
type LayerRow = { name: string; label: string; color: string; visible: boolean; count: number };
const layers = ref<LayerRow[]>([]);
function refreshLayers() {
  layers.value = (window as any).viewerLayers?.() ?? [];
}
function setLayer(label: string, on: boolean) {
  (window as any).setViewerLayerVisible?.(label, on);
}
function showAllLayers() {
  layers.value.forEach(l => { if (!l.visible) setLayer(l.label, true); });
}
function refreshViewerColors() { refreshColorbar(); refreshLayers(); }
onMounted(() => window.addEventListener('viewer-colors-changed', refreshViewerColors));
onBeforeUnmount(() => window.removeEventListener('viewer-colors-changed', refreshViewerColors));
watch([viewerCmap, () => store.modelPreviewState], () => nextTick(refreshViewerColors));
function onBedChange() {
  bedValue.value = _val('bedSizeSelect') || DEFAULT_BED;
  if (!pieceTouched.value) _setField('cityPieceMm', String(defaultPieceMm(_bed())));
  try {
    localStorage.setItem(BED_KEY, JSON.stringify(
      { value: _val('bedSizeSelect'), w: _val('bedCustomW'), h: _val('bedCustomH') }));
  } catch { /* storage unavailable: the default bed is used next time */ }
}
onMounted(() => {
  try {
    const saved = JSON.parse(localStorage.getItem(BED_KEY) || 'null');
    if (saved?.value) {
      if (saved.w) _setField('bedCustomW', String(saved.w));
      if (saved.h) _setField('bedCustomH', String(saved.h));
      _setField('bedSizeSelect', String(saved.value));
    }
  } catch { /* keep DEFAULT_BED */ }
  if (!_val('bedSizeSelect')) _setField('bedSizeSelect', DEFAULT_BED);
  onBedChange();
});

// mm/px is saved per region (presets.js, 1 mm per pixel by default). A new DEM keeps it: a
// model bigger than the bed is split into pieces, not shrunk (user, 2026-10-13); Fill bed
// shrinks it on request.
watch(() => store.lastDemData, (d: any) => {
  if (!d?.width || !d?.height || splitOn.value) return;
  const f = bedFit.value;
  if (!f || f.fits) return;
  setSplit(true);
});

// ── City model layers ────────────────────────────────────────────────────────
// Defaults mirror city2stl.city_model.DEFAULT_LAYERS; the export handler reads them back from
// the DOM ids (cityLayer_<id>_enabled/_mode/_value).
// value: extrude -> multiplier on real height; raised -> mm above; engraved/water -> mm deep.
interface CityLayer {
  id: string; label: string; icon: string; enabled: boolean; mode: string; value: number;
  modes: string[]; sub?: boolean;
  /** Left to the server (Built-up): the request leaves `enabled` out, so it turns on by itself on fine models. */
  auto?: boolean;
}
const SURFACE = ['raised', 'engraved'];
const MODE_LABEL: Record<string, string> = {
  extrude: 'Extrude', raised: 'Raised', engraved: 'Engraved', water: 'Cut',
};
// Trails: the engraved mode is "Cut in" (a constant-depth groove, default 0.6 mm, 0.2-3 mm).
const TRAIL_RAISED_MM = 0.3;
const TRAIL_CUT_MM = 0.6;
const TRAIL_CUT_MIN = 0.2;
const TRAIL_CUT_MAX = 3;
const isTrailCut = (l: CityLayer) => l.id === 'trails' && l.mode === 'engraved';
const modeLabel = (l: CityLayer, m: string) => (l.id === 'trails' && m === 'engraved' ? 'Cut in' : MODE_LABEL[m]);
const LAYER_DEFAULTS: CityLayer[] = [
  { id: 'buildings', label: 'Buildings', icon: '🏠', enabled: true, mode: 'extrude', value: 1, modes: ['extrude'] },
  // Listed inside the Buildings drill-in.
  { id: 'fortifications', label: 'Fortifications', icon: '', enabled: true, mode: 'extrude', value: 1, modes: ['extrude'], sub: true },
  { id: 'walls', label: 'City walls', icon: '', enabled: true, mode: 'extrude', value: 1, modes: ['extrude'], sub: true },
  { id: 'towers', label: 'Towers', icon: '', enabled: true, mode: 'extrude', value: 1, modes: ['extrude'], sub: true },
  { id: 'churches', label: 'Churches', icon: '', enabled: true, mode: 'extrude', value: 1, modes: ['extrude'], sub: true },
  { id: 'roads', label: 'Roads', icon: '🛣', enabled: true, mode: 'raised', value: 0.4, modes: SURFACE },
  { id: 'railways', label: 'Rail', icon: '🚆', enabled: true, mode: 'raised', value: 0.3, modes: SURFACE },
  // Off by default: turn on for hiking / mountain models (the Mountain preset does).
  { id: 'trails', label: 'Trails', icon: '🥾', enabled: false, mode: 'raised', value: 0.3, modes: SURFACE },
  { id: 'green', label: 'Parks / green', icon: '🌳', enabled: true, mode: 'raised', value: 0.2, modes: SURFACE },
  // OSM landuse (residential, commercial, retail, industrial) as a flat plateau under the buildings.
  // Auto: on by itself for models finer than 1:5000, where houses are too small to print one by one.
  { id: 'builtup', label: 'Built-up area', icon: '🏘', enabled: false, mode: 'raised', value: 0.5, modes: ['raised'], auto: true },
  { id: 'waterways', label: 'Water', icon: '💧', enabled: true, mode: 'water', value: 1.0, modes: ['water', 'engraved'] },
];
const cityLayers = ref<CityLayer[]>(LAYER_DEFAULTS.map((l) => ({ ...l })));
const topLayers = computed(() => cityLayers.value.filter((l) => !l.sub));
const subLayers = computed(() => cityLayers.value.filter((l) => l.sub));
/** Coarse tier (regions over 10 km across): smallest building by print size, or the fixed large-only floor. */
const coarseBuildings = ref<'print' | 'large'>('print');
async function onCoarseBuildings() {
  const w = window as any;
  if (w.appState?.osmCityDetail !== 'coarse') return;   // a normal-size region has no such cutoff
  await w.loadCityData?.();                             // the Edit panel's buildings follow the choice
  _emitChange('cityLayer_buildings_value');             // and the model rebuilds with it
}
/** The layer whose drill-in is open, or null for the list. */
const layerOpen = ref<string | null>(null);

/** Row summary: "Off", "× 1.0 height", "raised 0.4 mm", "cut 1.0 mm". */
function layerSummary(l: CityLayer): string {
  if (l.auto) return 'Auto';
  if (!l.enabled) return 'Off';
  const v = Number(l.value) || 0;
  if (l.mode === 'extrude') return `× ${v.toFixed(1)} height`;
  return `${l.mode === 'water' || isTrailCut(l) ? 'cut' : l.mode} ${v} mm`;
}
/** Tell the export modules (document-level listeners by id) that a real control changed. */
function _emitChange(id: string) {
  _el(id)?.dispatchEvent(new Event('change', { bubbles: true }));
}
async function setLayerMode(l: CityLayer, mode: string) {
  const wasOn = l.enabled && !l.auto;
  l.mode = mode;
  l.enabled = true;
  l.auto = false;
  if (l.id === 'trails') {   // each mode keeps its own usual amount
    if (mode === 'engraved' && l.value === TRAIL_RAISED_MM) l.value = TRAIL_CUT_MM;
    else if (mode === 'raised' && l.value === TRAIL_CUT_MM) l.value = TRAIL_RAISED_MM;
  }
  await nextTick();
  _emitChange(`cityLayer_${l.id}_mode`);
  if (l.id === 'trails') _emitChange('cityLayer_trails_value');
  if (!wasOn) _emitChange(`cityLayer_${l.id}_enabled`);
}
async function setLayerOff(l: CityLayer) {
  l.enabled = false;
  if (l.auto) l.auto = false;
  await nextTick();
  _emitChange(`cityLayer_${l.id}_enabled`);
}
/** Back to "the server decides" (Built-up). */
async function setLayerAuto(l: CityLayer) {
  l.enabled = false;
  l.auto = true;
  await nextTick();
  _emitChange(`cityLayer_${l.id}_enabled`);
}
/** Set one layer's row from outside (a saved region's settings, presets.js). */
(window as any).setCityLayer = async (id: string, patch: Partial<CityLayer>) => {
  const l = cityLayers.value.find((x) => x.id === id);
  if (!l) return;
  if (typeof patch.mode === 'string' && l.modes.includes(patch.mode)) l.mode = patch.mode;
  if (typeof patch.enabled === 'boolean') { l.enabled = patch.enabled; if (l.auto !== undefined) l.auto = false; }
  if (typeof patch.auto === 'boolean' && l.auto !== undefined) {
    l.auto = patch.auto;
    if (patch.auto) l.enabled = false;
  }
  if (Number.isFinite(patch.value)) l.value = Number(patch.value);
  await nextTick();
  for (const part of ['enabled', 'mode', 'value']) _emitChange(`cityLayer_${id}_${part}`);
};
async function resetLayers() {
  for (const d of LAYER_DEFAULTS) {
    const l = cityLayers.value.find((x) => x.id === d.id);
    if (l) Object.assign(l, d);
  }
  await nextTick();
  for (const l of cityLayers.value) {
    for (const part of ['enabled', 'mode', 'value']) _emitChange(`cityLayer_${l.id}_${part}`);
  }
}

// ── More card: one open section at a time ────────────────────────────────────
function toggleMore(id: string) {
  ui.openOnly(id, 'extrude' as UiTool['page']);
}
// Auto-rebuild wiring lives in modules/export/model-viewer.js (attached to the build
// inputs by id and to modelContainer visibility changes).

// The export lifecycle lives in modules/export/export-handlers.js, which is a
// plain ES module loaded outside the Vue bundle; reach it through window.
function resetCuts() {
    (window as any).resetPuzzleEdges?.();
}

function cancelExport() {
    (window as any).cancelExport?.();
}


</script>
<style scoped>
/* Extrude cards (design guidelines §4: cards 18 px radius, background steps, 11 px floor). */
.model-cards { display: flex; flex-direction: column; gap: 12px; }
.mcard { background: var(--panel-card, #232326); border-radius: 18px; padding: 14px 16px; }
.mcap {
  display: flex; align-items: center; gap: 6px; margin-bottom: 8px;
  font-size: 11px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--text-muted);
}
.mcap-link, .mlink {
  margin-left: auto; background: none; border: 0; padding: 0; cursor: pointer;
  color: #0a84ff; font-size: 12px; font-weight: 400; letter-spacing: 0; text-transform: none; text-decoration: none;
}
.mlink { margin-left: 8px; }
.mbig { font-size: 24px; font-weight: 700; letter-spacing: -0.01em; font-variant-numeric: tabular-nums; }
.mfit { font-size: 13px; margin-top: 4px; }
.mfit.ok, .mhint.ok { color: #30d158; }
.mfit.warn, .mhint.warn { color: #ff9f0a; }
.mhint { font-size: 12px; color: var(--text-muted); line-height: 1.4; }
/* Label with a hint under it, beside a control (Joints: Tabs per edge). */
.mstack { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; text-align: left; }
.mstack .mname { flex: none; }
.mstack .mhint { text-align: left; }
.mrow { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin: 6px 0 10px; }
.mname { font-weight: 600; font-size: 13px; color: var(--text, #e0e0e0); }
.mselect { background: #2c2c2e; color: inherit; border: 0; border-radius: 10px; padding: 6px 10px; font-size: 13px; }
.mnum { width: 60px; }
.mctl { margin: 12px 0; }
.mlbl { display: flex; justify-content: space-between; align-items: baseline; font-size: 13px; margin-bottom: 4px; }
.mlbl label { font-weight: 600; }
.mval { font-variant-numeric: tabular-nums; }
.mrange { width: 100%; accent-color: #0a84ff; }
.mswitch-row { margin-top: 14px; margin-bottom: 0; }
.msat .mswitch-row { margin-top: 10px; }
.msat-note { margin-top: 6px; }
.mswitch {
  appearance: none; -webkit-appearance: none; flex: none; position: relative; cursor: pointer;
  width: 40px; height: 24px; border-radius: 999px; background: #3a3a3c; margin: 0; transition: background .15s;
}
.mswitch::after {
  content: ""; position: absolute; top: 2px; left: 2px; width: 20px; height: 20px;
  border-radius: 50%; background: #fff; transition: left .15s;
}
.mswitch:checked { background: #30d158; }
.mswitch:checked::after { left: 18px; }
.mswitch:focus-visible { outline: 2px solid #0a84ff; outline-offset: 2px; }
.mseg { display: flex; background: #2c2c2e; border-radius: 10px; padding: 3px; gap: 2px; margin-bottom: 10px; }
.mseg button {
  flex: 1; border: 0; border-radius: 8px; padding: 5px 0; background: none; color: var(--text-muted);
  font-size: 12px; cursor: pointer;
}
.mseg button.on { background: #3a3a3c; color: #f5f5f7; font-weight: 600; }
.mseg-inline { width: 168px; margin-bottom: 0; }
.mseg-inline button { padding: 5px 8px; }
.mdownload { width: 100%; padding: 10px 0; font-size: 14px; font-weight: 600; border-radius: 12px; margin-bottom: 8px; }
.mchecks { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 14px; margin: 10px 0 4px; font-size: 12px; }
.mchecks label { display: flex; align-items: center; gap: 4px; cursor: pointer; }
/* Grouped rows (iOS-style): a hairline above every row but the first, chevrons in muted colour. */
.mgroup .grow {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  width: 100%; min-height: 38px; padding: 8px 0; border-top: 1px solid var(--border-color, #2c2c31);
  background: none; border-left: 0; border-right: 0; border-bottom: 0; color: inherit; font: inherit; text-align: left;
}
.grow-btn { cursor: pointer; }
.mgroup .grow-back { border-top: 0; cursor: pointer; color: #0a84ff; font-size: 13px; font-weight: 600; }
.grow-title { margin-left: 8px; color: var(--text, #e0e0e0); }
.grow-note { flex-wrap: wrap; }
.chev { color: var(--text-muted); font-size: 13px; }
.lbl { display: flex; align-items: center; gap: 9px; }
.ic { width: 22px; text-align: center; font-size: 13px; }
.alink { background: none; border: 0; padding: 0; cursor: pointer; color: #0a84ff; font-size: 13px; }
.mnum-sm { width: 44px; }
.msub { display: flex; align-items: center; gap: 8px; }
.msection { padding: 6px 0 10px; border-top: 1px solid var(--border-color, #2c2c31); }
.mnote { margin-top: 8px; }
.mseg-auto { width: auto; }
.mbadge {
  display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-top: 8px;
  padding: 8px 10px; border-radius: 10px; background: rgba(255, 159, 10, 0.14); color: #ff9f0a; font-size: 12px;
}
.mbadge-links { white-space: nowrap; font-weight: 600; }
.mbadge .alink { font-size: 12px; font-weight: 600; }
/* Real controls that buttons drive: out of sight, still in the DOM and the tab order is skipped. */
.vh { position: absolute; width: 1px; height: 1px; opacity: 0; overflow: hidden; clip: rect(0 0 0 0); pointer-events: none; }
.model-progress { margin-bottom: 0; }
.model-scale-info { display: block; font-size: 11px; color: #9cc; margin-top: 2px; }
/* Cards sit on the page background (guidelines §4: background steps, no frame around cards). */
#modelRightPanel.model-sidebar { background: transparent; border: 0; box-shadow: none; padding: 0; }

/* Model | Pieces | Print overlays (F-VIEWMODES). Wrappers pass drags to the orbit controls. */
.vm-layer { position: absolute; inset: 0; pointer-events: none; z-index: 5; font-size: 12px; color: #f5f5f7; }
.vm-chip { background: rgba(44, 44, 46, 0.92); border-radius: 10px; pointer-events: auto; }
/* Top right and below the viewer's stats lines (top left), so neither covers the other. */
.vm-switch { position: absolute; top: 10px; right: 10px; display: flex; padding: 3px; gap: 2px; }
.vm-switch button, .vm-toolbar button {
  border: 0; background: none; color: var(--text-muted, #98989d); cursor: pointer; border-radius: 8px; font-size: 12px;
}
.vm-switch button { flex: 1 1 0; min-width: 64px; padding: 5px 14px; text-align: center; }
.vm-switch button.on, .vm-toolbar button.on { background: #3a3a3c; color: #f5f5f7; font-weight: 600; }
.vm-toolbar { position: absolute; left: 10px; top: 92px; display: flex; flex-direction: column; padding: 4px; gap: 2px; }
.vm-toolbar button { display: flex; align-items: center; gap: 8px; padding: 7px 10px; text-align: left; }
.vm-toolbar button.on { color: #0a84ff; }
.vm-ic { width: 14px; text-align: center; }
.vm-bar { position: absolute; right: 10px; top: 50%; transform: translateY(-50%); display: flex; gap: 8px; padding: 8px; height: 220px; }
.vm-legend { position: absolute; right: 10px; top: 50%; transform: translateY(-50%); display: flex; flex-direction: column; gap: 6px; padding: 8px 10px; min-width: 150px; }
.vm-legend-row { display: flex; align-items: center; gap: 8px; font-size: 12px; }
.vm-legend-dot { width: 10px; height: 10px; border-radius: 50%; flex: none; }
.vm-legend-name { flex: 1; }
.vm-legend-all { align-self: flex-end; background: none; border: 0; padding: 0; font-size: 12px; color: #0a84ff; cursor: pointer; }
.vm-bar-grad { width: 12px; border-radius: 6px; }
.vm-bar-labels { display: flex; flex-direction: column; justify-content: space-between; font-size: 11px; font-variant-numeric: tabular-nums; }
/* Above the preview status box at the bottom left. */
.vm-info { position: absolute; left: 10px; bottom: 72px; display: flex; align-items: center; gap: 10px; padding: 6px 10px; font-size: 11px; max-width: 70%; }
.vm-ramp { display: flex; align-items: center; gap: 6px; }
.vm-ramp select { background: #3a3a3c; color: inherit; border: 0; border-radius: 6px; padding: 2px 6px; font-size: 11px; }
.vm-scale { color: var(--text-muted, #98989d); }
.vm-placeholder.vm-card { display: flex; flex-direction: column; align-items: center; gap: 10px; text-align: center; pointer-events: auto; }
.vm-note { font-size: 11px; color: var(--text-muted, #98989d); max-width: 260px; }
.vm-err { color: #ff6961; }
.vm-btn { border: 0; background: #3a3a3c; color: #f5f5f7; border-radius: 8px; padding: 6px 12px; font-size: 12px; cursor: pointer; }
.vm-btn.vm-primary { background: #0a84ff; font-weight: 600; }
.vm-link { border: 0; background: none; color: #0a84ff; cursor: pointer; font-size: 12px; padding: 0; }
.vm-stale { color: #ff9f0a; font-weight: 600; }
.vm-prog { width: 220px; height: 6px; border-radius: 3px; background: #3a3a3c; overflow: hidden; }
.vm-prog > div { height: 100%; background: #0a84ff; }
.vm-pieces { position: absolute; right: 10px; top: 56px; width: 250px; max-height: calc(100% - 140px); display: flex; flex-direction: column; gap: 8px; padding: 10px; }
.vm-pieces-head { display: flex; justify-content: space-between; align-items: center; }
.vm-pieces-list { overflow-y: auto; display: flex; flex-direction: column; gap: 2px; }
.vm-prow { display: flex; align-items: center; gap: 8px; padding: 4px 6px; border-radius: 8px; cursor: pointer; }
.vm-prow.sel { background: #3a3a3c; }
.vm-dot { width: 10px; height: 10px; border-radius: 50%; flex: none; }
.vm-pkey { font-weight: 600; width: 38px; }
.vm-psize { flex: 1; color: var(--text-muted, #98989d); font-variant-numeric: tabular-nums; font-size: 11px; }
.vm-explode { display: flex; align-items: center; gap: 8px; }
.vm-explode input { flex: 1; min-width: 0; }
.vm-print select { flex: 1; min-width: 0; background: #3a3a3c; color: inherit; border: 0; border-radius: 6px; padding: 3px 6px; font-size: 12px; }
.vm-print .vm-btn:disabled { opacity: 0.45; cursor: default; }
.vm-prog-full { width: 100%; }
.vm-layer-row input, .vm-switch-row input { flex: 1; min-width: 0; }
.vm-switch-row { justify-content: space-between; }
/* Not .vm-legend: that class is the Model view's floating layers legend (absolute, right). */
.vm-glegend { display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
.vm-leg-row { display: flex; align-items: center; gap: 8px; }
.vm-leg-row span { flex: 1; }
.vm-leg-sw { width: 14px; height: 14px; border-radius: 3px; flex: none; }
.vm-leg-bar { height: 10px; border-radius: 5px; }
.vm-leg-vals { display: flex; justify-content: space-between; font-variant-numeric: tabular-nums; }
.vm-switch-row input { flex: none; }
.vm-layer-text { font-variant-numeric: tabular-nums; max-width: none; }
.vm-stats { display: grid; grid-template-columns: auto 1fr; gap: 4px 12px; margin: 0; font-variant-numeric: tabular-nums; }
.vm-stats dt { color: var(--text-muted, #98989d); }
.vm-stats dd { margin: 0; text-align: right; font-weight: 600; }
.vm-print-btns { display: flex; gap: 8px; margin-top: 10px; }
.vm-printbar { position: absolute; left: 50%; bottom: 64px; /* above the preview status box at the bottom-left */ transform: translateX(-50%); width: min(420px, calc(100% - 40px)); padding: 8px 14px; }
.vm-layer-text { font-variant-numeric: tabular-nums; color: var(--text-muted, #98989d); white-space: nowrap; }
.vm-pnote { margin-top: 6px; }
.vm-pselect { flex: 0 1 auto; min-width: 0; max-width: 70%; margin-left: 10px; text-overflow: ellipsis; } /* shrinks in a narrow panel; the full text is in the open list */
.vm-pbtn { margin-top: 10px; margin-bottom: 0; }
.vm-val { font-weight: 600; font-variant-numeric: tabular-nums; }
.mgroup .grow .mhint { text-align: right; }
.vm-print-btns .vm-btn { flex: 1; text-align: center; text-decoration: none; }
.vm-placeholder { position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%); padding: 18px 26px; font-size: 14px; pointer-events: none; }
/* F-CUT: chip naming the cut on show, the first line of the bottom-left caption (.model-overlay). */
.cut-chip { display: block; width: max-content; margin-bottom: 5px; pointer-events: none;
  background: rgba(31, 111, 214, 0.95); color: #fff; font-weight: 600; font-size: 12px; padding: 4px 10px; border-radius: 10px; }
</style>
