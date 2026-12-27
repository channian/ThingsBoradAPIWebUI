// 依圖控系列專案脈絡圖呈現既有架構。瀏覽與篩選只改畫面，不發送建點、重載或備份請求。
;(() => {
    const { ref, computed, nextTick, watch, onBeforeUnmount } = Vue
    const { icon, art, tile, block, face, cut, wire, lamp } = window.KisArt

    // 所有圖示由本地固定圖元組合，外部傳入的頻道、Job、表名僅作為文字呈現。
    function emblem(kind) {
        if (['job', 'pg', 'rack', 'ora'].includes(kind)) return art(kind)
        const glyph = {
            web: 'M14 17h19m-15 4-3 3 3 3m11-6 3 3-3 3m-7 1 3-8',
            monitor: 'M13 23h5l3-6 4 11 3-8 2 3h5',
            end: 'M15 27V17h6v10zm10 0v-6h6v6zM14 14h18',
        }
        let drawing = tile
        if (kind === 'api') {
            drawing += block(7, 18, 15, 18, 13) + block(7, 10, 15, 18, 6)
                + wire('M10 15l7 3.5m-7 5 7 3.5M26 18l10-5m-10 9 10-5', 1.4) + lamp(18, 29)
                + '<g transform="translate(33 28) skewY(-22)">'
                + face('M-8-6L0-10 8-6V0Q8 7 0 11Q-8 7-8 0Z', 'var(--tint)', 1.4)
                + wire('M-4 0l3 3 5-6', 2) + '</g>'
        } else {
            drawing += face('M20 30h8v5l5 2v2H15v-2l5-2Z', 'var(--tint)')
                + face('M7 8l3-3h30l2 2v22l-3 3H8l-2-2V10Z')
                + cut('M6 10l4-5h30l2 2-3 3Z', .26) + cut('M39 9l3-2v22l-3 3Z', .45)
                + face('M10 12h26v17H10Z', 'var(--tint)') + wire(glyph[kind], 1.65) + lamp(37, 9, 1.5)
        }
        return `<svg class="emblem ${kind}" viewBox="0 0 48 48" aria-hidden="true" fill="none"
                     stroke="currentColor" stroke-linejoin="round" stroke-linecap="round">${drawing}</svg>`
    }

    const nodes = {
        kis: {
            title: 'KIS 建點管理', code: 'ThingsBoradAPIWebUI', note: 'CSV 六步驟匯入與批次刪除',
            x: 32, y: 28, symbol: 'web',
            text: '工程師先預覽，再把建點要求交給 Gateway。第四步分別寫入 TagSystem 與 Collector 設定庫，第六步核對受影響的 Job 並重載。',
            action: { label: '匯入建點', event: 'navigate', target: 'add' },
        },
        gateway: {
            title: 'Kepware API Gateway', code: 'KepwareAPIWeb', note: 'JWT、限流、稽核與備份',
            x: 356, y: 28, symbol: 'api',
            text: 'KIS 透過 REST 呼叫 Gateway，由它操作 KEPServerEX。Kepware Monitor 也經由此介面處理事件與定期專案備份。',
            action: { label: '查詢 Channel', event: 'browse', target: 'all' },
        },
        kepware: {
            title: 'KEPServerEX × N', code: ':57412 / :49320', note: '依 Channel、棟別及園區路由',
            x: 680, y: 208, symbol: 'rack',
            text: '建點時寫入感測器位址。採集時由 Collector 使用 Channel、Device、群組與 Tag Name 組合的 OPC UA 位址訂閱。連接埠沿用原圖，實際值依各台設定。',
            action: { label: '查詢 Channel', event: 'browse', target: 'all' },
        },
        catalog: {
            title: 'PostgreSQL 點位主檔', code: 'tags / table_endpoint_map', note: '分庫管理點位與訂閱清單',
            x: 32, y: 208, symbol: 'pg',
            text: 'TagSystem 主庫的 tags 管理點位，Collector 設定庫的 tags 保存訂閱位址。Job 依 table_endpoint_map 將完整目標表名對應到 endpoint_id。',
            action: { label: '核對雙庫寫入', event: 'navigate', target: 'add/3' },
        },
        collector: {
            title: 'Collector 轉拋 Job', code: '20190418 / collector', note: 'OPC UA 訂閱與 /reload',
            x: 356, y: 388, symbol: 'job',
            text: 'KIS 呼叫指定 Job 的 /reload。Job 依 Endpoint ID 和目標表對照重新讀取啟用中的點位，向 KEPServerEX 訂閱。各 Job 按設定寫往一種目的資料庫。',
            action: { label: '查看重載待辦', event: 'navigate', target: 'add/5' },
        },
        monitor: {
            title: 'Kepware Monitor', code: 'KepwareMonitorOPC', note: '告警、事件與定期專案備份',
            x: 1004, y: 208, symbol: 'monitor',
            text: '透過 OPC UA 監控 KEPServerEX，透過 Gateway 處理定期備份與事件。這裡僅顯示架構關係，請在 Monitor 確認備份結果與即時告警。',
        },
        sink: {
            title: '時序目標庫', code: 'TimescaleDB / Oracle', note: '依 target_table 分廠區寫入',
            x: 680, y: 388, symbol: 'ora',
            text: 'Collector 將採集值寫入目的表。圖中 PostgreSQL 端沿用原圖的 TimescaleDB 標示。Oracle 需指定 Schema，PG 使用裸表名。實際資料庫種類與轉拋狀況請向現場核對。',
            action: { label: '檢視多表頻道', event: 'browse', target: 'many' },
        },
        consumer: {
            title: '下游應用', code: 'ASEJOBS / vocdatatrs', note: '水情、EnMS 與 VOC 轉拋',
            x: 1004, y: 388, symbol: 'end',
            text: '下游應用從時序目標庫讀取資料，用於水情、能源管理及 VOC 轉拋。此圖未接入下游程式的執行狀態。',
        },
    }
    const symbols = Object.fromEntries(Object.values(nodes).map(({symbol}) => [symbol, { template: emblem(symbol) }]))
    const categories = { create: '建點設定', reload: 'Reload 呼叫', data: '資料或呼叫' }

    // 箭頭方向依原圖，包含控制呼叫和資料流。所有座標均以 1280 × 528 為基準。
    const edges = [
        ['kis', 'gateway', 'REST', 'create', 'M276 81H354', 316, 67, '送出建點要求'],
        ['gateway', 'kepware', 'Config / OPC UA', 'create', 'M600 64H792Q802 64 802 74V206', 702, 49, '套用 Kepware 設定'],
        ['kis', 'catalog', '寫入主檔', 'data', 'M154 140V206', 199, 175, '寫入管理資料與訂閱設定'],
        ['kis', 'collector', '/reload', 'reload', 'M276 115H306Q316 115 316 125V413Q316 423 326 423H354', 272, 362, '要求重載訂閱'],
        ['catalog', 'collector', '點位清單', 'data', 'M154 320V453Q154 463 164 463H354', 243, 449, '讀取已啟用的訂閱清單'],
        ['kepware', 'collector', 'OPC UA 訂閱', 'data', 'M680 280H488Q478 280 478 290V386', 578, 265, '傳回訂閱讀值'],
        ['monitor', 'kepware', 'OPC UA', 'data', 'M1004 264H926', 964, 249, '監控伺服器'],
        ['monitor', 'gateway', '定期備份與事件', 'data', 'M1126 208V120Q1126 110 1116 110H812A10 10 0 0 0 792 110H602', 964, 95, '呼叫 Gateway 處理專案備份與事件'],
        ['collector', 'sink', '寫入', 'data', 'M600 444H678', 640, 428, '依目標表寫入讀值'],
        ['sink', 'consumer', '讀取', 'data', 'M924 444H1002', 964, 428, '提供下游應用所需資料'],
    ].map(([from, to, label, type, path, x, y, note], id) => ({ from, to, label, type, path, x, y, note, id }))
    const traces = [
        { name: '全部路徑', ids: edges.map(e => e.id), hint: '箭頭標示呼叫或資料傳遞方向。點選節點可查看用途與相鄰連線。' },
        { name: '建點與主檔', ids: [0, 1, 2], hint: 'KIS 透過 Gateway 建點，再分別更新 TagSystem 與 Collector 的點位資料。' },
        { name: '重載訂閱', ids: [2, 3, 4], hint: '清單更新後，KIS 呼叫指定 Job 的 /reload，Job 重新讀取點位清單。' },
        { name: '採集與轉拋', ids: [4, 5, 8, 9], hint: 'Job 依清單訂閱 KEPServerEX 的讀值，寫入目標庫供下游讀取。' },
        { name: '監控與備份', ids: [6, 7], hint: 'Monitor 透過 OPC UA 監控 KEPServerEX，並透過 Gateway 處理備份與事件。' },
    ]

    const EdgeList = {
        props: { links: { type: Array, required: true } },
        emits: ['select'],
        setup: () => ({ nodes }),
        template: `
        <ul class="kt-relations">
            <li v-for="link in links" :key="link.id" class="kt-edge" :class="'kt-' + link.type">
                <div>
                    <button type="button" @click="$emit('select', link.from)">{{ nodes[link.from].title }}</button>
                    ${icon('arrow', 16)}<span class="kt-sr">至</span>
                    <button type="button" @click="$emit('select', link.to)">{{ nodes[link.to].title }}</button>
                </div>
                <span>{{ link.label }} · {{ link.note }}</span>
            </li>
        </ul>`,
    }

    window.KisTopology = {
        components: { EdgeList },
        props: {
            channel: { type: Object, default: null },
            canOperate: { type: Boolean, default: false },
        },
        emits: ['navigate', 'browse', 'inspect'],
        setup(props, { emit }) {
            const trace = ref(0)
            const drawing = ref(window.innerWidth > 760)
            const scale = ref(100)
            const viewport = ref(null)
            const links = computed(() => traces[trace.value].ids.map(id => edges[id]))
            const active = computed(() => new Set(links.value.flatMap(link => [link.from, link.to])))
            const dialog = ref(null)
            const selected = ref(null)
            const current = computed(() => nodes[selected.value])
            const neighbors = computed(() => edges.filter(e => e.from === selected.value || e.to === selected.value))
            const action = computed(() => {
                const jump = current.value?.action
                return jump?.event === 'navigate' && !props.canOperate ? null : jump
            })

            // 橫向捲動或放大後切換流程，讓第一個相關節點進入畫面。
            function revealTrace() {
                const view = viewport.value
                if (!view || !drawing.value) return
                const members = [...active.value].map(key => nodes[key])
                const left = Math.min(...members.map(n => n.x)) - 32
                const top = Math.min(...members.map(n => n.y)) - 28
                view.scrollLeft = view.scrollWidth * left / 1280
                view.scrollTop = view.scrollHeight * top / 528
            }
            watch([trace, drawing], revealTrace, { flush: 'post' })
            watch(scale, value => { if (value === 100) revealTrace() }, { flush: 'post' })

            async function selectNode(key) {
                selected.value = key
                await nextTick()
                const box = dialog.value
                if (!box) return
                if (!box.open) box.showModal()
                box.scrollTop = 0
                box.querySelector('h2').focus({ preventScroll: true })
            }
            function follow() {
                const jump = action.value
                if (!jump) return
                dialog.value.close()
                emit(jump.event, jump.target)
            }
            onBeforeUnmount(() => dialog.value?.close())
            return {
                nodes, symbols, categories, traces, edges, trace, drawing, scale, viewport, links, active,
                dialog, current, neighbors, action, selectNode, follow,
            }
        },
        template: `
        <div class="kis-topology">
            <div class="kt-title">
                <div>
                    <h1>系統拓樸圖</h1>
                    <small>圖控系列專案脈絡圖　·　{{ Object.keys(nodes).length }} 個節點，{{ edges.length }} 條連線</small>
                </div>
                <div class="kt-actions">
                    <button type="button" class="btn btn-outline" @click="$emit('navigate', 'home')">${icon('tree')}返回總覽</button>
                    <button type="button" class="btn btn-primary" @click="$emit('browse', 'all')">${icon('search')}查詢 Channel</button>
                </div>
            </div>
            <div v-if="channel" class="kt-context">
                <strong>{{ channel.ch }}</strong>${icon('arrow')}<span>{{ channel.gw }}</span>
                <small v-if="channel.shared">跨台同名</small>
                <template v-if="channel.jobs?.length">
                    ${icon('arrow')}<span>Job　{{ channel.jobs.join('、') }}</span>
                </template>
                <span v-if="channel.tables?.length">目標表　{{ channel.tables.join('、') }}</span>
                <span v-if="!channel.jobs?.length || !channel.tables?.length">尚無確認的完整轉拋路徑</span>
                <button type="button" @click="$emit('inspect')">頻道明細 ${icon('right', 16)}</button>
                <p v-if="channel.warnings?.length" role="status">{{ channel.warnings.join('、') }}</p>
            </div>
            <section class="kt-panel" aria-label="圖控系統關聯">
                <div class="kt-toolbar">
                    <div class="kt-filters" role="group" aria-label="選擇流程">
                        <button type="button" v-for="(flow, i) in traces" :key="flow.name" @click="trace=i"
                                :aria-pressed="trace===i">{{ flow.name }}</button>
                    </div>
                    <div class="kt-filters kt-mode" role="group" aria-label="顯示方式">
                        <button type="button" :aria-pressed="drawing" @click="drawing=true">${icon('tree',17)}拓樸圖</button>
                        <button type="button" :aria-pressed="!drawing" @click="drawing=false">${icon('list',17)}連線清單</button>
                    </div>
                </div>
                <p class="kt-note" role="status">{{ traces[trace].hint }}</p>
                <div v-show="drawing" class="kt-scroll" ref="viewport" tabindex="0" role="region" aria-label="系統關聯圖，可橫向捲動">
                    <div class="kt-graph" :style="{ '--scale': scale/100 }">
                        <svg class="kt-wires" viewBox="0 0 1280 528" aria-hidden="true">
                            <defs>
                                <marker v-for="(_, type) in categories" :key="type" :id="'kt-tip-'+type"
                                        markerWidth="7" markerHeight="6" refX="6.5" refY="3" orient="auto">
                                    <path d="M0 0L7 3 0 6Z" :fill="'var(--kt-'+type+')'"/>
                                </marker>
                            </defs>
                            <g v-for="edge in edges" :key="edge.id"
                               :class="['kt-'+edge.type, { 'kt-fade': !traces[trace].ids.includes(edge.id) }]">
                                <path :d="edge.path" fill="none" :stroke="'var(--kt-'+edge.type+')'" stroke-width="2"
                                      :marker-end="'url(#kt-tip-'+edge.type+')'"/>
                                <text :x="edge.x" :y="edge.y" :fill="'var(--kt-'+edge.type+')'"
                                      text-anchor="middle" dominant-baseline="middle">{{ edge.label }}</text>
                            </g>
                        </svg>
                        <button type="button" v-for="(node, key) in nodes" :key="key" @click="selectNode(key)"
                                :class="['kt-node', 'kt-'+key, { 'kt-idle': !active.has(key) }]"
                                :style="{ left: (node.x / 12.8) + '%', top: (node.y / 5.28) + '%' }">
                            <span>
                                <component :is="symbols[node.symbol]"/>
                                <span><b>{{ node.title }}</b><small>{{ node.code }}</small></span>
                            </span>
                            <span>{{ node.note }}${icon('right',14)}</span>
                        </button>
                    </div>
                </div>
                <edge-list v-show="!drawing" :links="links" @select="selectNode"/>
                <div class="kt-legend">
                    <div>
                        <span v-for="(text,type) in categories" :key="type" :class="'kt-'+type">{{ text }}</span>
                        <span class="kt-key">API 樞紐</span>
                    </div>
                    <div class="kt-zoom" v-if="drawing">
                        <button type="button" :disabled="scale<=100" aria-label="縮小" @click="scale-=25">−</button>
                        <button type="button" :aria-label="scale+'% 重設縮放'" title="重設縮放" @click="scale=100">{{ scale }}%</button>
                        <button type="button" :disabled="scale>=200" aria-label="放大" @click="scale+=25">＋</button>
                    </div>
                </div>
            </section>
            <div class="kt-caption">
                <span>本圖說明系統關係。即時運作狀態請至各服務確認。</span>
                <a href="/static/kepware-context-map.svg" download="kepware-context-map.svg">下載原圖 SVG ${icon('arrow',16)}</a>
            </div>
            <dialog class="kt-detail" ref="dialog" aria-labelledby="kt-node-title" @click.self="dialog.close()">
                <div v-if="current">
                    <div class="kt-head">
                        <h2 id="kt-node-title" tabindex="-1">{{ current.title }}</h2>
                        <button type="button" aria-label="關閉" @click="dialog.close()">${icon('close',20)}</button>
                    </div>
                    <div class="kt-body">
                        <div class="kt-identity">
                            <component :is="symbols[current.symbol]"/>
                            <div><code>{{ current.code }}</code><br>{{ current.note }}</div>
                        </div>
                        <p>{{ current.text }}</p>
                        <h3>相鄰連線</h3>
                        <edge-list :links="neighbors" @select="selectNode"/>
                    </div>
                    <div class="kt-actions">
                        <button type="button" class="btn btn-outline" @click="dialog.close()">返回{{ drawing?'拓樸圖':'連線清單' }}</button>
                        <button type="button" class="btn btn-primary" v-if="action" @click="follow">
                            ${icon('arrow')}{{ action.label }}
                        </button>
                    </div>
                </div>
            </dialog>
        </div>`,
    }
})()
