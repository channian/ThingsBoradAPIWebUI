// 總覽只讀取設定與歷史。所有異動須回到原作業介面確認。
;(() => {
    const { ref, computed, watch, nextTick, onBeforeUnmount } = Vue
    const { icon, art } = window.KisArt
    const unique = rows => [...new Set(rows.filter(Boolean))]
    const matches = (q, ...fields) => fields.flat(Infinity).join(' ').toLowerCase().includes(q.trim().toLowerCase())
    const dbName = kind => ({postgresql: 'PostgreSQL', oracle: 'Oracle'})[kind] || kind
    const stamp = value => value ? String(value).replace('T',' ').slice(5,16) : '—'
    const state = t => t.cancelled ? '已取消' : t.conflicts?.length ? '衝突停送' :
        t.fail ? '有失敗' : t.skip ? '有略過' : t.success === t.total ? '已完成' : '未完成'
    const filters = { all:'全部', shared:'跨台同名', missing:'待核對', many:'多張目標表' }
    const pageSize = 8
    const notices = {
        unavailable:'Collector 設定庫無法讀取', disabled:'尚未設定 Collector 資料庫',
        restricted:'目前權限僅顯示 Gateway 結構',
    }
    window.KisDashboard = {
        components: { KisTopology: window.KisTopology },
        props: ['active','canOperate','admin','headers','tabs','steps','sections','refsList','types'],
        emits: ['navigate','logs'],
        setup(props, { emit, expose }) {
            const data = ref(null), history = ref([]), busy = ref(false)
            const error = ref(''), historyError = ref(false), updated = ref('')
            const dialog = ref(null), mode = ref(''), current = ref(null), task = ref(null)
            const focusChannel = ref(null), zone = ref(''), gateway = ref(''), filter = ref('all')
            const q = ref(''), word = ref(''), page = ref(1)
            const controller = new AbortController()
            async function read(url) {
                const response = await fetch(url, {headers:props.headers(), signal:controller.signal, cache:'no-store'})
                if (!response.ok) throw new Error(response.status)
                return response.json()
            }
            async function refresh() {
                if (busy.value) return
                busy.value = true
                const [snapshot, tasks] = await Promise.allSettled([read('/api/dashboard'), read('/api/history')])
                if (controller.signal.aborted) return
                data.value = snapshot.value || null
                error.value = data.value ? '' : '無法載入總覽，請確認主庫連線後重新整理。'
                updated.value = new Date().toTimeString().slice(0,8)
                history.value = tasks.value || []
                historyError.value = tasks.status === 'rejected'
                if (!zones.value.includes(zone.value)) zone.value = ''
                busy.value = false
            }
            onBeforeUnmount(() => { controller.abort(); dialog.value?.close() })
            watch(() => props.active, tab => {
                if (tab === 'home') {
                    focusChannel.value = null
                    refresh()
                }
            }, { immediate:true })
            const gateways = computed(() => data.value?.gateways || [])
            const zones = computed(() => unique(gateways.value.map(g => g.zone)))
            const checked = computed(() => data.value?.collector_status === 'ok')
            const notice = computed(() => notices[data.value?.collector_status])
            const lanes = computed(() => gateways.value.filter(g => !zone.value || zone.value === g.zone).map(g => {
                const targets = g.channels.flatMap(c => c.targets)
                const jobs = unique(targets.map(t => t.job_name))
                const tables = unique(targets.map(t => t.target_table))
                const kinds = unique(targets.map(t => t.db_type))
                return {...g, jobs, tables, kinds, sites:unique(g.channels.flatMap(c => c.sites)),
                    endpoints:unique(targets.map(t => t.endpoint_id))}
            }))
            const channels = computed(() => gateways.value.flatMap(g => g.channels.map(c => ({
                ...c, ch:c.name, gw:g.name, gid:g.id, zone:g.zone,
                jobs:unique(c.targets.map(t => t.job_name)), tables:unique(c.targets.map(t => t.target_table)),
                missing:checked.value && (!c.targets.length || c.warnings.length > 0),
            }))))
            const visible = computed(() => channels.value.filter(c => !zone.value || c.zone === zone.value))
            const missing = computed(() => visible.value.filter(c => c.missing).length)
            const shared = computed(() => unique(visible.value.filter(c => c.shared).map(c => c.ch)).length)
            function matchChannel(c, query) {
                return matches(query, c.ch, c.gw, c.zone, c.sites, c.tables, c.jobs,
                    c.devices.map(d => [d.name,d.groups]), c.targets.map(t => [t.endpoint_id, dbName(t.db_type)]))
            }
            const filtered = computed(() => visible.value.filter(c => (!gateway.value || c.gid === gateway.value)
                && (filter.value === 'all' || (filter.value === 'many' ? c.tables.length > 1 : c[filter.value]))
                && matchChannel(c, q.value)))
            const pages = computed(() => Math.max(1, Math.ceil(filtered.value.length / pageSize)))
            const rows = computed(() => filtered.value.slice((page.value-1)*pageSize, page.value*pageSize))
            watch([gateway,filter,q,zone], () => { page.value = 1 })
            watch(zone, () => { gateway.value = '' })
            const pending = computed(() => [
                ['reload','待重載','sync',5], ['kw','Kepware 待建點','upload',2],
                ['pg','PG 待匯入','blank',3], ['scale','Scale 待設定','tune',4],
            ].map(([key,label,symbol,index]) => ({ key,label,symbol,index,n:data.value?.pending[key] })).filter(p => p.n))
            const taskName = t => (props.types[t.type] || t.type) + (t.dry_run ? '（預演）' : '')
            const results = computed(() => {
                const list = []
                function add(title, detail, run) {
                    if (matches(word.value,title,detail)) list.push({title,detail,run})
                }
                props.tabs.forEach(t => add(t.label,'主選單',() => go(t.id)))
                add('系統拓樸圖','架構與連線',() => topology(null))
                if (props.canOperate) props.steps.forEach((s,i) => add(s.label,'匯入建點 Step '+(i+1),() => go('add/'+i)))
                props.sections.forEach(s => add(s.label,'系統設定',() => go('settings/'+s.key)))
                props.refsList.forEach(r => add(r.label,'參照表 · '+r.table,() => go('settings/pg/'+r.key)))
                if (word.value.trim()) {
                    channels.value.filter(c => matchChannel(c,word.value)).forEach(c =>
                        list.push({title:c.ch,detail:'Channel · '+c.gw,run:() => inspect(c)}))
                    history.value.forEach(t => add(taskName(t),t.task_id+' '+(t.csv_filename || ''),() => showTask(t)))
                    list.push({title:'查詢 Tag 名稱「'+word.value.trim()+'」',detail:'點位查詢',
                               run:() => go('tagSearch',word.value.trim())})
                }
                return list
            })
            async function show(name) {
                mode.value = name
                await nextTick()
                const el = dialog.value
                if (!el) return
                if (!el.open) el.showModal()
                el.scrollTop = 0
                const target = el.querySelector('input') || el.querySelector('h2')
                target?.focus({preventScroll:true})
            }
            function close() { dialog.value?.close() }
            function go(dest, value) { close(); emit('navigate',dest,value) }
            function topology(c) { focusChannel.value = c; go('topology') }
            function openSearch() { word.value = ''; show('search') }
            function browse(kind='all',gid='') {
                q.value = ''
                filter.value = kind
                gateway.value = gid
                page.value = 1
                show('directory')
            }
            function inspect(c) { current.value = c; show('inspect') }
            function showTask(t) { task.value = t; show('task') }
            expose({openSearch})
            return { data,history,busy,error,historyError,updated,refresh,dialog,mode,current,task,focusChannel,
                zone,gateway,filter,q,word,page,gateways,zones,checked,notice,lanes,visible,missing,shared,filtered,
                pages,rows,pending,taskName,results,show,close,go,topology,browse,inspect,showTask,
                icon,art,filters,stamp,state,dbName }
        },
        template: `
        <div class="db-scope">
          <template v-if="active==='home'">
            <div class="db-title">
                <h1>系統總覽</h1>
                <button class="db-refresh" @click="refresh" :disabled="busy" aria-label="重新整理總覽">
                    ${icon('sync',16)}{{ busy?'讀取中…':updated }}
                </button>
                <template v-if="canOperate">
                    <button class="btn btn-outline" @click="go('delete')">${icon('trash',16)}刪除點位</button>
                    <button class="btn btn-primary" @click="go('add')">${icon('plus',18)}匯入建點</button>
                </template>
            </div>
            <p v-if="error" class="db-alert" role="alert">{{ error }}</p>
            <p v-if="busy && !data" class="db-empty" role="status">讀取點位、結構快取與目標表對照中…</p>
            <template v-if="data">
                <div class="db-card db-metrics">
                    <button @click="go('query')">管理點位 <b>{{ data.tag_count.toLocaleString() }}</b> 個</button>
                    <button @click="go('settings/gateways')">Gateway <b>{{ gateways.length }}</b> 台</button>
                    <button v-if="canOperate" @click="go('settings/jobs')">Primary Job <b>{{ data.jobs.length }}</b> 啟用</button>
                    <button @click="$refs.todo.scrollIntoView({block:'center'})">待處理 <b>{{ pending.length }}</b> 類</button>
                </div>
                <section class="db-card">
                    <div class="db-head">
                        <h2>資料流向</h2>
                        <button class="db-soft" @click="topology(null)">${icon('tree',16)}系統拓樸圖</button>
                        <div class="db-tools">
                            <button v-if="missing" class="db-warn" @click="browse('missing')">待核對 {{ missing }}</button>
                            <button v-if="shared" @click="browse('shared')">跨台同名 {{ shared }} 組</button>
                            <select v-model="zone" aria-label="篩選園區">
                                <option value="">全部園區</option><option v-for="z in zones" :key="z">{{ z }}</option>
                            </select>
                            <button class="btn btn-primary" @click="browse()">${icon('search',16)}查詢 Channel（{{ visible.length }}）</button>
                        </div>
                    </div>
                    <p v-if="notice && !data.warnings.length" class="db-alert">{{ notice }}</p>
                    <p v-for="w in data.warnings" :key="w" class="db-alert">{{ w }}</p>
                    <div class="db-lanes" :class="{limited:!canOperate}">
                        <div class="db-label"><span>現場頻道</span><span>Kepware Gateway</span>
                            <template v-if="canOperate"><span>已對應的 Job</span><span>目標資料庫</span></template>
                        </div>
                        <p class="db-empty" v-if="!lanes.length">尚無 Gateway，請至系統設定核對。</p>
                        <div v-for="(lane,i) in lanes" :key="lane.id" class="db-lane">
                            <button @click="browse('all',lane.id)">
                                <span v-html="art(i%2?'yard':'plant')"></span>
                                <span><b>{{ lane.channels.length }} 個 Channel ${icon('right',13)}</b>
                                    <small>{{ lane.zone || '未指定園區' }}{{ lane.sites.length?' · '+lane.sites.length+' 個棟別':'' }}</small></span>
                            </button>
                            <button @click="browse('all',lane.id)" :title="lane.name">
                                ${art('rack')}
                                <span><b>{{ lane.name }}</b><small>{{ lane.synced_at?'同步於 '+stamp(lane.synced_at):'無快取紀錄' }}</small></span>
                            </button>
                            <template v-if="canOperate">
                                <button @click="browse('all',lane.id)" :title="lane.jobs.join('、')">
                                    ${art('job')}
                                    <span><b>{{ lane.jobs.length>1?lane.jobs.length+' 個 Job':lane.jobs[0] || '尚未核對' }}</b>
                                        <small>{{ lane.endpoints.join('、') || '無已確認的對應' }}</small></span>
                                </button>
                                <button @click="browse('all',lane.id)" :title="lane.tables.join('、')">
                                    <span v-html="art(lane.kinds[0]==='oracle'?'ora':'pg')"></span>
                                    <span><b>{{ lane.kinds.map(dbName).join(' / ') || '—' }}</b>
                                        <small>{{ lane.tables.length }} 張已確認目標表</small></span>
                                </button>
                            </template>
                        </div>
                    </div>
                </section>
            </template>
            <div class="db-bottom">
                <section class="db-card">
                    <div class="db-head"><h2>${icon('history')}近期任務</h2>
                        <button @click="go('history')">全部紀錄 ${icon('arrow',16)}</button>
                    </div>
                    <div class="db-task db-label"><span>開始時間</span><span>作業類型</span><span>成功 / 總數</span><span>狀態</span></div>
                    <button class="db-task" v-for="t in history.slice(0,5)" :key="t.task_id" @click="showTask(t)">
                        <code>{{ stamp(t.started_at) }}</code><span>{{ taskName(t) }}</span>
                        <span>{{ t.success }} / {{ t.total }}</span>
                        <span :class="state(t)==='已完成'?'db-ok':'db-issue'">●　{{ state(t) }}</span>${icon('right',14)}
                    </button>
                    <p v-if="!history.length" class="db-empty">{{ historyError?'無法讀取任務歷史':busy?'載入中…':'尚無任務紀錄' }}</p>
                </section>
                <section class="db-card" ref="todo">
                    <div class="db-head"><h2>${icon('list')}待辦事項 <small v-if="pending.length" class="db-warn">{{ pending.length }}</small></h2></div>
                    <button class="db-todo" v-for="p in pending" :key="p.key" @click="go('add/'+p.index)">
                        <span v-html="icon(p.symbol,20)"></span>
                        <span><b>{{ p.label }}</b><small>Step {{ p.index+1 }} · {{ p.n }} {{ p.key==='reload'?'個 Job':'筆點位' }}</small></span>
                        ${icon('right',15)}
                    </button>
                    <p v-if="!pending.length" class="db-empty">{{ !data?(busy?'載入中…':'待辦狀態未知'):'目前沒有待辦事項' }}</p>
                </section>
            </div>
            <p class="db-foot">資料來自結構快取與設定快照。即時連線及採集狀態請至各服務確認。</p>
          </template>
          <kis-topology v-else-if="active==='topology'" :can-operate="canOperate" :channel="focusChannel"
              @navigate="go" @browse="browse($event)" @inspect="inspect(focusChannel)"></kis-topology>

          <dialog ref="dialog" class="db-dialog" :class="{directory:mode==='directory'}" @click.self="close" aria-labelledby="db-dialog-title">
            <div>
                <div class="db-head">
                    <h2 id="db-dialog-title" tabindex="-1">{{ ({directory:'查詢 Channel',search:'搜尋點位、頻道或功能',inspect:'Channel 明細',task:'任務明細'})[mode] }}</h2>
                    <button @click="close" aria-label="關閉">${icon('close',20)}</button>
                </div>
                <div class="db-body">
                    <template v-if="mode==='search'">
                        <input class="input" type="search" v-model="word" aria-label="全站搜尋" placeholder="輸入 Tag、Channel、任務或功能" @keydown.enter.prevent="!$event.isComposing && results[0]?.run()">
                        <button v-for="(r,i) in results" :key="i" class="db-result" @click="r.run()">
                            <b>{{ r.title }}</b><small>{{ r.detail }}</small>${icon('right',15)}
                        </button>
                    </template>
                    <template v-if="mode==='directory'">
                        <div class="db-controls">
                            <input class="input" type="search" v-model="q" aria-label="搜尋 Channel" placeholder="頻道、棟別、Device、群組、Job 或表名">
                            <select v-model="zone" aria-label="園區"><option value="">全部園區</option><option v-for="z in zones" :key="z">{{ z }}</option></select>
                            <select v-model="gateway" aria-label="Gateway"><option value="">全部 Gateway</option><option v-for="g in lanes" :key="g.id" :value="g.id">{{ g.name }}</option></select>
                        </div>
                        <div class="db-controls">
                            <template v-for="(label,k) in filters" :key="k">
                                <button v-if="checked || ['all','shared'].includes(k)" :aria-pressed="filter===k" @click="filter=k">{{ label }}</button>
                            </template>
                            <small>{{ filtered.length }} 筆</small>
                        </div>
                        <p v-if="notice" class="db-alert">{{ notice }}</p>
                        <button class="db-result" v-for="c in rows" :key="c.gid+'-'+c.ch" @click="inspect(c)">
                            <span><b>{{ c.ch }}</b><small>{{ c.gw }} · {{ c.zone || '未指定園區' }} · {{ c.devices.length }} 個 Device</small></span>
                            <span><small v-if="c.shared" class="db-soft">跨台同名</small> <small v-if="c.missing" class="db-warn">待核對</small></span>
                            <span v-if="checked"><b>{{ c.jobs.join('、') || '—' }}</b><small>{{ c.tables.length }} 張目標表</small></span>${icon('right',15)}
                        </button>
                        <p v-if="!rows.length" class="db-empty">{{ error || '沒有符合條件的 Channel。請核對篩選條件或至 Step 3 同步結構。' }}</p>
                        <div class="db-actions"><button @click="page--" :disabled="page<=1">上一頁</button>{{ page }} / {{ pages }}<button @click="page++" :disabled="page>=pages">下一頁</button></div>
                    </template>
                    <template v-if="mode==='inspect'">
                        <h3>{{ current.ch }} <small v-if="current.shared" class="db-soft">跨台同名</small></h3>
                        <p>{{ current.gw }} · {{ current.zone || '未指定園區' }}　{{ current.sites.join('、') }}</p>
                        <h3>Device 與群組</h3>
                        <p v-if="!current.devices.length">尚無 Device 快取</p>
                        <details v-for="d in current.devices" :key="d.name" :open="current.devices.length===1">
                            <summary>{{ d.name }} · {{ d.groups.length }} 個群組</summary>
                            <code v-for="g in d.groups" :key="g">{{ g }}</code>
                        </details>
                        <h3 v-if="canOperate">已核對的目標表</h3>
                        <p v-if="notice">{{ notice }}</p>
                        <p v-if="checked && !current.targets.length">尚無可確認的啟用訂閱路徑。</p>
                        <p v-for="w in current.warnings" :key="w" class="db-alert">{{ w }}</p>
                        <p v-for="t in current.targets" :key="t.target_table"><b>{{ t.target_table }}</b><br>{{ dbName(t.db_type) }} · {{ t.job_name }} · {{ t.endpoint_id }}</p>
                        <div class="db-actions">
                            <button @click="show('directory')">回頻道清單</button>
                            <button class="btn btn-primary" @click="topology(current)">${icon('tree')}系統拓樸圖</button>
                        </div>
                    </template>
                    <template v-if="mode==='task'">
                        <h3>{{ taskName(task) }} · {{ state(task) }}</h3>
                        <code>{{ task.task_id }}</code>
                        <p>{{ task.csv_filename }}　{{ task.started_at }}</p>
                        <p>共 {{ task.total }} 筆，成功 {{ task.success }}，失敗 {{ task.fail }}，略過 {{ task.skip || 0 }}</p>
                        <p v-for="c in task.conflicts" :key="c.gateway" class="db-alert">{{ c.gateway }} · {{ c.path }} 衝突，後續 {{ c.remaining }} 筆未送出</p>
                        <div class="db-actions"><button @click="go('history')">任務歷史</button>
                            <button class="btn btn-primary" v-if="admin" @click="close(); $emit('logs',task.task_id)">操作日誌</button>
                        </div>
                    </template>
                </div>
            </div>
          </dialog>
        </div>`,
    }
})()
