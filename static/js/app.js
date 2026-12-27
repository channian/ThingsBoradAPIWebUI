const { createApp, reactive, ref, computed, watch, onMounted, nextTick } = Vue

// 背景任務進度區元件（Step 3 / Step 5 / 批次刪除共用）。純呈現：所有狀態都在 setup() 的 task 物件裡，
// 動作（取消、查看佇列…）以事件交回 setup()。模板在 index.html 的 #task-panel-tpl。
const TaskPanel = {
    props: {
        task: { type: Object, required: true },   // _newTask() 產生的任務狀態
        label: { type: String, default: '' },     // 結果標題用，例如「建點」「Scale 設定」「預演」
        canCancel: { type: Boolean, default: false },
    },
    emits: ['cancel', 'queue', 'resume', 'history'],
    setup(props) {
        const stateText = (g) => {
            if (g.state === 'queued') return g.position ? `排隊中（前面 ${g.position} 個）` : '排隊中'
            if (g.state === 'running') return '執行中'
            if (g.state === 'cancelled') return '已取消'
            if (g.state === 'conflict') return '衝突停送'
            if (g.state === 'failed') return '失敗'
            // done：任務被取消且這台還有沒處理完的筆數 → 視為已取消
            if (props.task.cancelled && (g.success + g.fail + g.skip) < g.total) return '已取消'
            return '完成'
        }
        const stateClass = (g) => {
            const t = stateText(g)
            if (g.state === 'queued') return 'pill-warn'
            if (g.state === 'running') return 'pill-info'
            if (g.state === 'failed' || g.state === 'conflict') return 'pill-err'
            if (t === '已取消') return 'pill-muted'
            return 'pill-ok'
        }
        const pct = (n, total) => (total ? Math.min(100, n / total * 100) : 0)
        // 排隊提示：任何一台還在排隊（送出後第一次輪詢前以送出回應的 queued 為準）
        const queuedNow = computed(() => {
            const t = props.task
            if (t.done) return false
            if (t.gateways.length) return t.gateways.some(g => g.state === 'queued')
            return t.submitQueued
        })
        const excludedText = computed(() => {
            const ex = props.task.excluded
            if (!ex) return ''
            const parts = []
            if (ex.other_gateway) parts.push(`屬於其他 Gateway 的 ${ex.other_gateway} 筆`)
            if (ex.blocked) parts.push(`無法判斷所屬 Gateway 的 ${ex.blocked} 筆`)
            return parts.length ? `已排除（不送出、不計入）：${parts.join('、')}` : ''
        })
        const running = computed(() => !!props.task.id && !props.task.done && !props.task.lost && !props.task.stalled)
        const visible = computed(() => {
            const t = props.task
            return !!(t.submitting || t.id || t.error)
        })
        const errorsShown = computed(() => (props.task.summary?.errors || []).slice(0, 10))

        // 「Kepware 未套用」警告：summary.details 裡 kind === 'not_applied' 的項目（Kepware 回 success，
        // 但回報部分屬性沒被套用）。不影響成功／失敗計數；details 缺少、非陣列、夾雜其他項目都要安全忽略。
        const NOT_APPLIED_SHOWN = 20
        const notApplied = computed(() => {
            const d = props.task.summary?.details
            return Array.isArray(d) ? d.filter(x => x && x.kind === 'not_applied') : []
        })
        const naOpen = ref(true)         // 清單展開／收合
        const naAll = ref(false)         // 超過 20 筆時是否展開全部
        const naShown = computed(() => naAll.value ? notApplied.value : notApplied.value.slice(0, NOT_APPLIED_SHOWN))
        const naMore = computed(() => Math.max(0, notApplied.value.length - NOT_APPLIED_SHOWN))
        watch(() => props.task, () => { naOpen.value = true; naAll.value = false })   // 新任務：回到預設
        const naStepText = (s) => (s === 'create' ? '建點' : s === 'scale' ? 'Scale' : (s || ''))
        const naKeysText = (x) => (Array.isArray(x.keys) ? x.keys.filter(k => k).join('、') : '')
        return { stateText, stateClass, pct, queuedNow, excludedText, running, visible, errorsShown,
                 NOT_APPLIED_SHOWN, notApplied, naOpen, naAll, naShown, naMore, naStepText, naKeysText }
    },
    template: '#task-panel-tpl',
}

createApp({
    setup() {
        // ── Auth ──
        const auth = reactive({
            token: localStorage.getItem('kep_token') || '',
            user: localStorage.getItem('kep_user') || '',
            role: localStorage.getItem('kep_role') || '',
            displayName: localStorage.getItem('kep_display') || '',
        })
        const loginForm = reactive({ username: '', password: '', error: '', busy: false })

        function _headers() {
            return auth.token
                ? { 'Authorization': `Bearer ${auth.token}`, 'Content-Type': 'application/json' }
                : { 'Content-Type': 'application/json' }
        }

        // FormData（multipart）專用：只帶 Authorization，讓瀏覽器自行設定 multipart boundary
        function _authHeader() {
            return auth.token ? { 'Authorization': `Bearer ${auth.token}` } : {}
        }

        async function doLogin() {
            loginForm.busy = true; loginForm.error = ''
            try {
                const resp = await fetch('/api/user/login', {
                    method: 'POST', headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ username: loginForm.username, password: loginForm.password }),
                })
                if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail || '登入失敗') }
                const data = await resp.json()
                auth.token = data.token; auth.user = data.username
                auth.role = data.role; auth.displayName = data.display_name || ''
                localStorage.setItem('kep_token', data.token)
                localStorage.setItem('kep_user', data.username)
                localStorage.setItem('kep_role', data.role)
                localStorage.setItem('kep_display', data.display_name || '')
                loginForm.username = ''; loginForm.password = ''
                _initAfterLogin()
            } catch (e) { loginForm.error = e.message }
            finally { loginForm.busy = false }
        }

        function doLogout() {
            auth.token = ''; auth.user = ''; auth.role = ''; auth.displayName = ''
            localStorage.removeItem('kep_token'); localStorage.removeItem('kep_user')
            localStorage.removeItem('kep_role'); localStorage.removeItem('kep_display')
            _resetState()
        }

        // 統一 401 處理：任何 API 回 401（且仍持有 token）視為登入過期，自動登出
        const _nativeFetch = window.fetch.bind(window)
        window.fetch = async (...args) => {
            const resp = await _nativeFetch(...args)
            if (resp.status === 401 && auth.token) {
                doLogout()
            }
            return resp
        }

        // 登出時清空所有記憶體狀態，避免換使用者後殘留前一人資料
        function _resetState() {
            stagingRequest++
            _taskEpoch++          // 讓進行中的任務輪詢迴圈停止，不把舊使用者的任務狀態寫進新工作階段
            gwList.value = []; selectedGwId.value = null
            Object.assign(structureSync, { loading: false, results: [], done: 0, total: 0 })
            closeQueuePanel()
            Object.assign(queuePanel, { data: [], error: '', note: '' })
            Object.assign(routeMap, { list: [], unmappedSites: [], unmappedZones: [], error: '', formError: '', saving: false })
            routeDataVersion.value = 0
            Object.assign(imp, { fileName: null, totalRows: 0, headers: [], preview: [], importing: false, result: null, uploadId: null })
            Object.assign(staging, { data: [], total: 0, page: 0, totalPages: 0, filterTb: '', filterPg: '', filterScale: '', clearing: false, deleting: false, selectedIds: [] })
            Object.assign(kwDerive, { data: [], loading: false, executing: false, savingOverrides: false, task: _newTask(), previewToken: '', derivedGw: undefined, derivedVer: 0 })
            Object.assign(pgDerive, newPgPreview())
            refForm.key = refForm.value = ''
            Object.assign(scaleDerive, { data: [], loading: false, executing: false, task: _newTask(), notBuiltCount: 0, previewToken: '', derivedGw: undefined, derivedVer: 0 })
            Object.assign(collectorState, { testing: false, status: null, message: '' })
            jobsRequest++; previewRequest++
            Object.assign(jobs, newJobsState())
            jobForm.value = null
            Object.assign(pgConn, { testing: false, status: '', statusText: '未連線' })
            Object.assign(delState, { fileName: null, totalRows: 0, uploadId: null, page: 0, executing: false, task: _newTask(), resultDry: true })
            Object.assign(dbQuery, { conditions: [{ field: 'tagname', op: 'contains', value: '' }], logic: 'AND', page: 0, totalPages: 0, total: 0, loading: false, exporting: false, results: [], sqlPreview: '' })
            Object.assign(ioMapping, { fileA: null, fileB: null, executing: false, mappingId: null, result: null, data: [], columns: [] })
            historyList.value = []
            userList.value = []; resetActivityLogs()
            Object.keys(refData).forEach(k => delete refData[k]); activeRefTable.value = null
            chat.messages = []; chat.open = false
            importStep.value = 0; activeTab.value = 'home'
        }

        // ── Clock ──
        const clock = ref(new Date().toLocaleTimeString('zh-TW', { hour12: false }))
        setInterval(() => { clock.value = new Date().toLocaleTimeString('zh-TW', { hour12: false }) }, 1000)

        // ── Tabs ──
        const tabs = [
            { id: 'home', label: '系統總覽' },
            { id: 'import', label: '匯入建點' },
            { id: 'delete', label: '批次刪除' },
            { id: 'query', label: '點位查詢' },
            { id: 'iomap', label: 'IO Map' },
            { id: 'history', label: '任務歷史' },
            { id: 'settings', label: '系統設定' },
        ]
        const activeTab = ref('home')
        const overview = ref(null)
        const dark = ref(localStorage.getItem('kis_theme') === 'dark')
        function toggleTheme() {
            dark.value = !dark.value
            localStorage.setItem('kis_theme', dark.value ? 'dark' : 'light')
        }
        watch(dark, value => {
            document.documentElement.dataset.theme = value ? 'dark' : 'light'
        }, { immediate: true })

        // 導覽只切換畫面。建點、預演、寫入與重載均由原操作頁確認。
        function navigate(dest, value) {
            const [page, step, sub] = dest.split('/')
            if (page === 'add') {
                const index = Number(step || 0)
                if (!Number.isInteger(index) || !importSteps[index]) return
                activeTab.value = 'import'
                if (index === importStep.value && index === 5 && canOperate.value) loadJobs()
                importStep.value = index
            } else if (page === 'settings' && step) {
                openSettings(step, sub)
            } else if (page === 'tagSearch') {
                activeTab.value = 'query'
                dbQuery.conditions = [{ field: 'tagname', op: 'contains', value }]
                searchTags(true)
            } else if (page === 'topology' || tabs.some(t => t.id === page)) {
                activeTab.value = page
            }
        }
        watch(activeTab, tab => {
            if (!auth.token) return
            nextTick(() => {
                document.querySelector('.kis-nav [aria-current]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
                window.scrollTo(0, 0)
                document.querySelector('main')?.focus({ preventScroll: true })
            })
        })
        function keyboardNav(e) {
            if (!auth.token || e.altKey || e.ctrlKey || e.metaKey || e.isComposing ||
                e.target.closest('input, textarea, select, [contenteditable]') ||
                document.querySelector('dialog[open], .modal-overlay')) return
            if (e.key === '/') {
                e.preventDefault()
                overview.value?.openSearch()
            } else if (/^[1-7]$/.test(e.key)) {
                navigate(tabs[Number(e.key) - 1].id)
            }
        }
        onMounted(() => window.addEventListener('keydown', keyboardNav))
        Vue.onUnmounted(() => window.removeEventListener('keydown', keyboardNav))

        // ── Gateway Management ──
        const gwList = ref([])
        // 目前選擇的 Gateway（Step 3 / Step 5 / 批次刪除三個分頁共用）：null＝自動（每筆依 channel 與
        // 棟別/園區對應表送往所屬的 Gateway）；有值＝只處理屬於這台的點，其他台的點略過。預設自動。
        const selectedGwId = ref(null)
        const selectedGw = computed(() => gwList.value.find(g => g.id === selectedGwId.value) || null)
        const canOperate = computed(() => auth.role === 'admin' || auth.role === 'operator')
        const gwForm = reactive({
            show: false, editing: null,
            name: '', url: '', username: '', password: '',
            zone: '', verify_ssl: true, is_default: false, error: '',
        })

        async function loadGateways() {
            try {
                const resp = await fetch('/api/kw/gateways', { headers: _headers() })
                if (resp.status === 401) { doLogout(); return }
                if (resp.ok) {
                    gwList.value = await resp.json()
                    // 預設是「自動」，不再自動選 is_default；已選的 Gateway 若被刪除了就退回自動
                    if (selectedGwId.value && !gwList.value.some(g => g.id === selectedGwId.value)) selectedGwId.value = null
                }
            } catch (e) { console.error('載入 Gateway 失敗:', e) }
        }

        async function saveGw() {
            gwForm.error = ''
            if (!gwForm.name || !gwForm.url || !gwForm.username) {
                gwForm.error = '名稱、URL、帳號為必填'; return
            }
            if (!gwForm.editing && !gwForm.password) {
                gwForm.error = '新增時密碼為必填'; return
            }
            try {
                const body = {
                    name: gwForm.name, url: gwForm.url, username: gwForm.username,
                    verify_ssl: gwForm.verify_ssl, zone: gwForm.zone || null,
                    is_default: gwForm.is_default,
                }
                if (gwForm.password) body.password = gwForm.password
                let resp
                if (gwForm.editing) {
                    resp = await fetch(`/api/kw/gateways/${gwForm.editing}`, {
                        method: 'PUT', headers: _headers(), body: JSON.stringify(body),
                    })
                } else {
                    resp = await fetch('/api/kw/gateways', {
                        method: 'POST', headers: _headers(), body: JSON.stringify(body),
                    })
                }
                if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail || '操作失敗') }
                gwForm.show = false
                _resetGwForm()
                await loadGateways()
                routeDataVersion.value++      // Gateway 名稱／網址可能變了，已推導的預覽表提示過期
            } catch (e) { gwForm.error = e.message }
        }

        function editGw(g) {
            gwForm.editing = g.id; gwForm.name = g.name; gwForm.url = g.url
            gwForm.username = g.username; gwForm.password = ''
            gwForm.zone = g.zone || ''; gwForm.verify_ssl = g.verify_ssl
            gwForm.is_default = g.is_default; gwForm.error = ''
            gwForm.show = true
        }

        async function deleteGw(id) {
            if (!confirm('確定刪除此 Gateway？')) return
            try {
                const resp = await fetch(`/api/kw/gateways/${id}`, { method: 'DELETE', headers: _headers() })
                if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail) }
                if (selectedGwId.value === id) selectedGwId.value = null
                await loadGateways()
                routeDataVersion.value++
                loadRoutes()      // 指向被刪 Gateway 的對應會連帶刪除
            } catch (e) { alert('刪除失敗: ' + e.message) }
        }

        async function testGw(id) {
            try {
                const resp = await fetch(`/api/kw/gateways/${id}/test`, { method: 'POST', headers: _headers() })
                if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail) }
                const d = await resp.json()
                alert(d.message || '連線成功')
            } catch (e) { alert('連線失敗: ' + e.message) }
        }

        function _resetGwForm() {
            gwForm.editing = null; gwForm.name = ''; gwForm.url = ''
            gwForm.username = ''; gwForm.password = ''; gwForm.zone = ''
            gwForm.verify_ssl = true; gwForm.is_default = false; gwForm.error = ''
        }

        // ── Structure Sync ──
        // results：最近一次同步每台 Gateway 的結果 [{id, name, ok, channels, devices, groups, error}]；
        // 選定單台＝只同步那台，自動＝依序同步全部 Gateway（失敗不中斷其他台）
        const structureSync = reactive({ loading: false, results: [], done: 0, total: 0 })

        // 路由資料版本：結構同步或對應表變動後 +1，用來判斷已推導的預覽表是否過期（見 kwStale / scaleStale）
        const routeDataVersion = ref(0)

        // 把錯誤回應轉成可讀文字：FastAPI 的 detail 可能是字串（我們自己丟的 HTTPException）
        // 或物件陣列（請求格式驗證 422），兩種都處理；讀不到就退回 HTTP 狀態碼
        async function _respDetail(resp) {
            try {
                const e = await resp.json()
                const d = e && e.detail
                if (typeof d === 'string' && d) return d
                if (Array.isArray(d) && d.length) return d.map(x => x.msg || JSON.stringify(x)).join('；')
                if (d) return JSON.stringify(d)
            } catch (_) { /* 非 JSON 回應 */ }
            return `HTTP ${resp.status}`
        }

        async function _syncOneGateway(g) {
            try {
                const resp = await fetch(`/api/kw/gateways/${g.id}/sync`, { method: 'POST', headers: _headers() })
                if (!resp.ok) throw new Error(await _respDetail(resp))
                const d = await resp.json()
                return { id: g.id, name: g.name, ok: true, channels: d.channels, names: d.channel_names, devices: d.devices, groups: d.groups }
            } catch (e) { return { id: g.id, name: g.name, ok: false, error: e.message } }
        }

        async function syncStructure() {
            const targets = selectedGwId.value ? gwList.value.filter(g => g.id === selectedGwId.value) : gwList.value.slice()
            if (!targets.length) { alert('尚未設定任何 Gateway，請先到「設定」新增'); return }
            structureSync.loading = true; structureSync.results = []
            structureSync.done = 0; structureSync.total = targets.length
            for (const g of targets) {
                if (!auth.token) break          // 中途登出（401）就不再繼續
                structureSync.results.push(await _syncOneGateway(g))
                structureSync.done++
            }
            structureSync.loading = false
            routeDataVersion.value++            // 結構變了，已推導的路由／驗證可能過期
        }

        // ── Import Flow ──
        const importSteps = [
            { label: 'CSV 上傳' },
            { label: '暫存表' },
            { label: 'Kepware 建點' },
            { label: 'PG Import' },
            { label: 'Scale 設定' },
            { label: 'Collector' },
        ]
        const importStep = ref(0)

        // Step 1: CSV Upload
        const imp = reactive({
            fileName: null, totalRows: 0, headers: [], preview: [],
            importing: false, result: null, uploadId: null,
        })

        async function _uploadCSV(file) {
            const form = new FormData()
            form.append('file', file)
            try {
                const resp = await fetch('/api/csv/upload', { method: 'POST', headers: _authHeader(), body: form })
                if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail) }
                const data = await resp.json()
                imp.uploadId = data.upload_id; imp.headers = data.headers
                imp.preview = data.preview; imp.totalRows = data.total_rows
                imp.fileName = data.filename; imp.result = null
            } catch (e) { alert('CSV 上傳失敗: ' + e.message) }
        }

        function handleFile(e) {
            const file = e.target.files[0]
            if (file) _uploadCSV(file)
        }

        function onDrop(e) {
            const file = e.dataTransfer.files[0]
            if (file && file.name.toLowerCase().endsWith('.csv')) _uploadCSV(file)
            else alert('請上傳 .csv 檔案')
        }

        async function importToStaging() {
            if (!imp.uploadId) return
            imp.importing = true
            try {
                const resp = await fetch('/api/pg/staging/import', {
                    method: 'POST', headers: _headers(),
                    body: JSON.stringify({ upload_id: imp.uploadId }),
                })
                if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail) }
                imp.result = await resp.json()
            } catch (e) { alert('匯入失敗: ' + e.message) }
            finally { imp.importing = false }
        }

        function resetUpload() {
            imp.fileName = null; imp.totalRows = 0; imp.headers = []
            imp.preview = []; imp.importing = false; imp.result = null; imp.uploadId = null
        }

        // Step 2: Staging
        const staging = reactive({
            data: [], total: 0, page: 0, totalPages: 0,
            filterTb: '', filterPg: '', filterScale: '',
            clearing: false, deleting: false, selectedIds: [],
        })

        async function clearStaging() {
            if (!confirm('確定要清空整個暫存表？此操作無法復原！')) return
            staging.clearing = true
            try {
                const resp = await fetch('/api/pg/staging/clear', { method: 'DELETE', headers: _headers() })
                if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail) }
                await loadStaging()
            } catch (e) { alert('清空失敗: ' + e.message) }
            finally { staging.clearing = false }
        }

        function toggleStagingSelectAll(e) {
            staging.selectedIds = e.target.checked ? staging.data.map(r => r.id) : []
        }

        function toggleStagingRow(id) {
            const idx = staging.selectedIds.indexOf(id)
            if (idx >= 0) staging.selectedIds.splice(idx, 1)
            else staging.selectedIds.push(id)
        }

        async function deleteSelectedStaging() {
            if (!staging.selectedIds.length) return
            if (!confirm(`確定要刪除選取的 ${staging.selectedIds.length} 筆暫存資料？此操作無法復原！`)) return
            staging.deleting = true
            try {
                const resp = await fetch('/api/pg/staging/delete', {
                    method: 'POST', headers: _headers(),
                    body: JSON.stringify({ ids: staging.selectedIds }),
                })
                if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail) }
                staging.selectedIds = []
                await loadStaging()
            } catch (e) { alert('刪除失敗: ' + e.message) }
            finally { staging.deleting = false }
        }

        let stagingRequest = 0
        watch(() => [staging.filterTb, staging.filterPg, staging.filterScale], () => {
            if (!auth.token || importStep.value !== 1) return
            staging.page = 0
            loadStaging()
        })
        watch(importStep, step => {
            if (step === 1) loadStaging()
            if (step === 5 && canOperate.value) loadJobs()
        })

        async function loadStaging() {
            const request = ++stagingRequest
            staging.selectedIds = []
            staging.data = []
            staging.error = ''
            try {
                const resp = await fetch('/api/pg/staging/query', {
                    method: 'POST', headers: _headers(),
                    body: JSON.stringify({
                        page: staging.page, page_size: 50,
                        tb_status: staging.filterTb || null,
                        pg_status: staging.filterPg || null,
                        scale_status: staging.filterScale || null,
                    }),
                })
                if (!resp.ok) throw new Error(await _respDetail(resp))
                const data = await resp.json()
                if (request !== stagingRequest) return
                if (staging.page > 0 && staging.page >= data.total_pages) {
                    staging.page = 0
                    return loadStaging()
                }
                staging.data = data.data; staging.total = data.total
                staging.totalPages = data.total_pages
            } catch (e) {
                if (request !== stagingRequest) return
                staging.error = '暫存表查詢失敗：' + e.message
                staging.total = staging.totalPages = 0
            }
        }

        // ── 背景任務（Step 3 建點 / Step 5 Scale / 批次刪除共用）──
        // 三個執行端點送出後都只回 task_id（HTTP 200＝任務已建立，可能正在排隊），
        // 要輪詢 GET /api/tasks/{id} 直到 done 才有結果。每個流程各有一個任務狀態物件（kwDerive.task 等）。
        const TASK_POLL_MS = 1000          // 輪詢間隔
        const TASK_POLL_MAX_FAIL = 10      // 連續失敗幾次才放棄（單次網路失敗不中斷）
        let _taskEpoch = 0                 // 登出時 +1，讓舊的輪詢迴圈自行結束

        const CANCEL_CONFIRM = '確定要取消嗎？排隊中的會立即退出；執行中的會在處理完目前這筆後停止，已完成的點位不會復原'

        function _newTask() {
            return {
                id: null, submitting: false, done: false,
                status: '',            // 伺服器回報：queued / running / done / cancelled
                cancelled: false,      // 是否已收到取消要求
                submitQueued: false, message: '', blocked: 0, excluded: null,   // 送出回應的內容
                progress: null, gateways: [], summary: null,
                cancelling: false, cancelError: '', error: '',
                lost: false, stalled: false,   // 404 任務遺失／連續輪詢失敗
            }
        }

        const _sleep = (ms) => new Promise(r => setTimeout(r, ms))

        function _applyTaskStatus(ts, st) {
            ts.status = st.status || ''
            ts.cancelled = !!st.cancelled
            ts.progress = st.progress || null
            ts.gateways = st.gateways || []
            if (st.done) { ts.done = true; ts.summary = st.summary || {} }
        }

        // 送出背景任務。成功回 true（ts 記下 task_id 與排隊／blocked／excluded 資訊）；
        // 失敗（400 無可處理資料、422 超過批次上限、429 佇列已滿、404…）把後端 detail 放進 ts.error 並回 false
        async function _startTask(ts, url, body, what) {
            ts.submitting = true
            try {
                const resp = await fetch(url, { method: 'POST', headers: _headers(), body: JSON.stringify(body) })
                if (!resp.ok) {
                    ts.stale = resp.status === 409
                    ts.error = `${what}未送出（HTTP ${resp.status}）：${await _respDetail(resp)}`
                    return false
                }
                const data = await resp.json()
                ts.id = data.task_id
                ts.submitQueued = !!data.queued
                ts.message = data.message || ''
                ts.blocked = data.blocked || 0
                ts.excluded = data.excluded || null
                return true
            } catch (e) {
                ts.error = `${what}未送出：${e.message}`
                return false
            } finally { ts.submitting = false }
        }

        // 輪詢到任務結束（沒有次數上限，排隊可能很久）。404＝伺服器重啟遺失任務；
        // 單次錯誤容忍重試，連續失敗 TASK_POLL_MAX_FAIL 次才標記 stalled（畫面提供「繼續追蹤」）。
        async function _trackTask(ts) {
            const epoch = _taskEpoch
            let fails = 0
            ts.stalled = false
            while (epoch === _taskEpoch && auth.token) {
                try {
                    const r = await fetch(`/api/tasks/${ts.id}`, { headers: _headers() })
                    if (epoch !== _taskEpoch) return
                    if (r.status === 404) { ts.lost = true; return }
                    if (!r.ok) throw new Error(`HTTP ${r.status}`)
                    const st = await r.json()
                    fails = 0
                    _applyTaskStatus(ts, st)
                    if (st.done) return
                } catch (e) {
                    if (epoch !== _taskEpoch) return
                    if (++fails >= TASK_POLL_MAX_FAIL) { ts.stalled = true; return }
                }
                await _sleep(TASK_POLL_MS)
            }
        }

        async function _refreshAfterTask(owner, ts, afterDone) {
            if (!ts.done || !afterDone) return
            if (ts.summary?.conflicts?.length) owner.previewToken = ''
            else await afterDone()
        }

        // 一個執行流程：送出 → 追蹤到結束 → afterDone（重新推導）。executing 從送出一路到結束（含排隊中），
        // 避免重複送出。owner 是 kwDerive / scaleDerive / delState。
        async function _runGatewayTask(owner, url, body, what, afterDone) {
            owner.executing = true
            owner.task = _newTask()
            const ts = owner.task                 // 取 reactive 代理，之後的寫入才會觸發畫面更新
            const epoch = _taskEpoch
            try {
                if (await _startTask(ts, url, body, what)) await _trackTask(ts)
            } finally {
                if (epoch === _taskEpoch) {
                    if (ts.stale && body.preview_token) owner.previewToken = ''
                    owner.executing = false
                }
            }
            if (epoch === _taskEpoch) await _refreshAfterTask(owner, ts, afterDone)
        }

        // 輪詢連續失敗後使用者按「繼續追蹤」
        async function resumeTask(owner, afterDone) {
            const ts = owner.task
            if (!ts.id || ts.done) return
            owner.executing = true
            const epoch = _taskEpoch
            try { await _trackTask(ts) }
            finally { if (epoch === _taskEpoch) owner.executing = false }
            if (epoch === _taskEpoch) await _refreshAfterTask(owner, ts, afterDone)
        }

        // 取消任務（進度區與作業佇列共用）。回 {ok, status, detail}；409＝已結束，視為正常。
        async function _cancelById(taskId) {
            try {
                const resp = await fetch(`/api/tasks/${taskId}/cancel`, { method: 'POST', headers: _headers() })
                if (resp.ok) return { ok: true, status: 200, detail: '' }
                return { ok: false, status: resp.status, detail: await _respDetail(resp) }
            } catch (e) { return { ok: false, status: 0, detail: e.message } }
        }

        async function cancelTask(owner) {
            const ts = owner.task
            if (!ts.id || ts.done || ts.cancelling) return
            if (!confirm(CANCEL_CONFIRM)) return
            ts.cancelling = true; ts.cancelError = ''
            const r = await _cancelById(ts.id)
            if (r.ok) return                       // 保持「取消中…」，輪詢會看到取消生效並走到 done
            ts.cancelling = false
            if (r.status === 409) return           // 剛好已結束：輪詢下一輪就會拿到 done 與結果
            ts.cancelError = r.status === 404 ? '任務已遺失，無法取消' : `取消失敗（${r.detail}）`
        }

        // ── Gateway 路由預覽（Step 3 / Step 5 推導表格共用）──
        // 推導結果每列帶 route {gateway_id, gateway_name, status, reason}：
        // single/ok/channel_only/map_only 可放行；conflict/conflict_channel/unrouted 無法判斷，不會送出
        const ROUTE_BLOCKED = ['conflict', 'conflict_channel', 'unrouted']

        function routeBlocked(r) { return !!r.route && ROUTE_BLOCKED.includes(r.route.status) }

        // 單台模式下，路由到其他台的列會被略過（無法判斷的列另外算「不會送出」）
        function rowSkipped(r) {
            return !!selectedGwId.value && !!r.route && !routeBlocked(r) && r.route.gateway_id !== selectedGwId.value
        }

        function routeBadge(r) {
            const rt = r.route
            if (!rt) return null
            if (rt.status === 'ok') return { text: '✓ 已對應', cls: 'pill-ok', title: rt.reason }
            if (rt.status === 'channel_only' || rt.status === 'map_only') {
                return { text: '⚠ 單一依據', cls: 'pill-warn', title: rt.reason }
            }
            if (ROUTE_BLOCKED.includes(rt.status)) return { text: '✗ 無法判斷', cls: 'pill-err', title: rt.reason }
            return null                            // single：不特別標
        }

        // 摘要：各 Gateway 筆數、無法判斷筆數、單台模式下將略過的筆數、實際會送出的筆數
        function _routeSummary(rows) {
            const sel = selectedGwId.value
            const per = new Map()
            let blocked = 0, skipOther = 0, willSend = 0
            for (const r of rows) {
                const rt = r.route
                if (!rt) { willSend++; continue }   // 沒有 route（舊後端）：交給後端判斷
                if (ROUTE_BLOCKED.includes(rt.status)) { blocked++; continue }
                const skip = !!sel && rt.gateway_id !== sel
                let g = per.get(rt.gateway_id)
                if (!g) { g = { id: rt.gateway_id, name: rt.gateway_name || `Gateway ${rt.gateway_id}`, count: 0, skip }; per.set(rt.gateway_id, g) }
                g.count++
                if (skip) skipOther++; else willSend++
            }
            return { gateways: [...per.values()], blocked, skipOther, willSend }
        }

        // 送出前確認文字的附註：說明有幾筆不會送出
        function _sendNotes(s) {
            const notes = []
            if (s.blocked) notes.push(`${s.blocked} 筆無法判斷所屬 Gateway，不會送出`)
            if (s.skipOther) notes.push(`${s.skipOther} 筆屬於其他 Gateway，將略過`)
            return notes.length ? `\n（另有 ${notes.join('；')}）` : ''
        }

        function _gwModeText() {
            return selectedGw.value ? `Gateway「${selectedGw.value.name}」（只處理屬於這台的點）` : '自動（每筆依 channel 與對應表送往所屬 Gateway）'
        }

        // Step 3: Kepware Derive + Execute
        // derivedGw / derivedVer：推導當時的 Gateway 選擇與路由資料版本，用來提示預覽表是否過期
        const kwDerive = reactive({
            data: [], loading: false, executing: false, savingOverrides: false,
            delay: 1.1, batchSize: 50, batchPause: 5, task: _newTask(),
            previewToken: '', derivedGw: undefined, derivedVer: 0,
        })
        const validBatch = size => Number.isInteger(size) && size > 0
        const kwBusy = computed(() => kwDerive.loading || kwDerive.executing || kwDerive.savingOverrides)
        const kwDirty = computed(() => kwDerive.data.some(_kwRowChanged))
        const kwRoute = computed(() => _routeSummary(kwDerive.data))
        const kwStale = computed(() => kwDerive.data.length > 0
            && (!kwDerive.previewToken || kwDerive.derivedGw !== selectedGwId.value || kwDerive.derivedVer !== routeDataVersion.value))

        // Kepware tag 資料型別 enum（依 Kepware API Gateway 文件）；實務上 9 成為 Float。
        // 但只有 KW_DATA_TYPES_CONFIRMED 列出的編號經過實測確認，其餘編號未驗證（選錯會建出錯誤型態的點位）。
        // 之後實測確認更多型態時，只要改這個陣列即可（下拉分組、⚠ 標記、確認視窗都會跟著變）。
        const KW_DATA_TYPES_CONFIRMED = [1, 7, 8]
        const _KW_DATA_TYPE_LIST = [
            { v: 1, label: 'Boolean' }, { v: 2, label: 'Char' }, { v: 3, label: 'Byte' },
            { v: 4, label: 'Short' }, { v: 5, label: 'Word' }, { v: 6, label: 'Long' },
            { v: 7, label: 'DWord' }, { v: 8, label: 'Float' }, { v: 9, label: 'Double' },
            { v: 10, label: 'String' }, { v: 11, label: 'BCD' }, { v: 12, label: 'LBCD' },
            { v: 13, label: 'Date' }, { v: 14, label: 'LLong' }, { v: 15, label: 'QWord' },
        ]
        const KW_DATA_TYPES = {
            confirmed: _KW_DATA_TYPE_LIST.filter(t => KW_DATA_TYPES_CONFIRMED.includes(t.v)),
            unverified: _KW_DATA_TYPE_LIST.filter(t => !KW_DATA_TYPES_CONFIRMED.includes(t.v)),
        }
        const KW_DATA_TYPE_UNVERIFIED_TIP = '此資料型態編號尚未經實測確認，請先在 Kepware 確認再執行'

        // 是否為未驗證型態：空值（null／undefined／''）不算（後端會用預設 Float）；不在 1–15 內的值也視為未驗證
        function kwTypeUnverified(v) {
            if (v === null || v === undefined || v === '') return false
            return !KW_DATA_TYPES_CONFIRMED.includes(Number(v))
        }

        // 下拉要能顯示「不在 1–15 清單內」的現值（否則下拉會變空白）
        function kwTypeKnown(v) {
            return _KW_DATA_TYPE_LIST.some(t => t.v === Number(v))
        }

        function _kwTypeLabel(v) {
            const t = _KW_DATA_TYPE_LIST.find(x => x.v === Number(v))
            return t ? t.label : `編號 ${v}`
        }

        // 提醒文字用：已確認型態的名稱（來自單一常數）與一組列所用到的未驗證型態名稱
        function _kwConfirmedNames() {
            return KW_DATA_TYPES.confirmed.map(t => t.label).join('、')
        }

        function _kwUnverifiedUsed(types) {
            return [...new Set(types)].sort((a, b) => a - b).map(_kwTypeLabel).join('、')
        }

        function _stampKwOrig(row) {
            row._origChannel = row.channel_name || ''
            row._origDevice = row.device_name || ''
            row._origTagGroups = row.tag_groups || ''
            row._origDataType = row.data_type
        }

        function _kwRowChanged(row) {
            return (row.channel_name || '') !== (row._origChannel ?? '')
                || (row.device_name || '') !== (row._origDevice ?? '')
                || (row.tag_groups || '') !== (row._origTagGroups ?? '')
                || row.data_type !== row._origDataType
        }

        // 記住請求送出當下的路由版本，避免推導途中切換 Gateway 後誤用舊結果。
        async function deriveGateway(owner, url, body, keepTask) {
            if (owner.loading || owner.executing || owner.savingOverrides) return
            const epoch = _taskEpoch
            const version = routeDataVersion.value
            if (selectedGwId.value) body.gateway_id = selectedGwId.value
            owner.loading = true
            owner.previewToken = ''
            if (keepTask !== true) owner.task = _newTask()
            try {
                const resp = await fetch(url, { method: 'POST', headers: _headers(), body: JSON.stringify(body) })
                if (!resp.ok) throw new Error(await _respDetail(resp))
                const data = await resp.json()
                if (epoch !== _taskEpoch) return
                owner.data = data.data || []
                if (owner === kwDerive) owner.data.forEach(_stampKwOrig)
                else owner.notBuiltCount = data.not_built_count || 0
                owner.previewToken = data.preview_token || ''
                owner.derivedGw = body.gateway_id || null
                owner.derivedVer = version
            } catch (e) { if (epoch === _taskEpoch) alert('推導失敗：' + e.message) }
            finally { if (epoch === _taskEpoch) owner.loading = false }
        }

        function deriveKw(keepTask) {
            return deriveGateway(kwDerive, '/api/kw/derive', { tb_status: 'pending' }, keepTask)
        }

        function gatewayBody(owner) {
            return { ids: owner.data.map(r => r.id), preview_token: owner.previewToken,
                gateway_id: owner.derivedGw, delay: owner.delay, batch_size: owner.batchSize, batch_pause: owner.batchPause }
        }

        async function saveAllKwOverrides() {
            if (!kwDerive.data.length || kwBusy.value) return
            const changed = kwDerive.data.filter(_kwRowChanged)
            if (!changed.length) { alert('沒有欄位變更，無需儲存'); return }
            // 變更列中有使用未驗證資料型態者：先確認（只提醒，不禁止）
            const unverified = changed.filter(r => kwTypeUnverified(r.data_type))
            if (unverified.length && !confirm(
                `有 ${unverified.length} 筆變更使用了尚未經實測確認的資料型態（${_kwUnverifiedUsed(unverified.map(r => r.data_type))}）。\n`
                + `目前只有 ${_kwConfirmedNames()} 已確認；型態編號選錯會建出錯誤型態的點位，請先在 Kepware 確認對應的編號。\n\n`
                + `確定要儲存這 ${changed.length} 筆變更嗎？`)) return
            const epoch = _taskEpoch
            kwDerive.previewToken = ''
            kwDerive.savingOverrides = true
            let saved = 0
            let errorMsg = ''
            for (const row of changed) {
                if (epoch !== _taskEpoch) return
                try {
                    const resp = await fetch('/api/pg/staging/kw-override', {
                        method: 'POST', headers: _headers(),
                        body: JSON.stringify({
                            id: row.id,
                            channel: row.channel_name || '',
                            device: row.device_name || '',
                            tag_groups: row.tag_groups || '',
                            data_type: row.data_type,
                        }),
                    })
                    if (!resp.ok) {
                        const e = await resp.json().catch(() => ({}))
                        errorMsg = e.detail || `HTTP ${resp.status}`
                        break
                    }
                    row.overridden = true; saved++
                    _stampKwOrig(row)
                } catch (e) { errorMsg = e.message; break }
            }
            if (epoch !== _taskEpoch) return
            kwDerive.savingOverrides = false
            if (errorMsg) {
                alert(`儲存失敗：${errorMsg}\n（已成功 ${saved} / ${changed.length} 筆，其餘未處理）`)
            } else {
                // 覆寫 channel 會改變該筆路由到哪台 Gateway：全部存妥後重新推導，預覽表的 Gateway／驗證欄才會跟著更新
                await deriveKw(true)
                alert(`儲存完成：共 ${saved} 筆已更新`)
            }
        }

        async function executeKw() {
            if (!kwDerive.data.length || kwBusy.value
                || kwStale.value || kwDirty.value || !validBatch(kwDerive.batchSize)) return
            const s = kwRoute.value
            if (!s.willSend) {
                alert('目前推導結果中沒有可送出的資料（全部無法判斷所屬 Gateway' + (selectedGwId.value ? '，或屬於其他 Gateway' : '') + '）。\n請確認各 Gateway 已同步結構，或到「設定 › Gateway 對應表」設定棟別/園區後重新推導。')
                return
            }
            const unverified = kwDerive.data.filter(r => !routeBlocked(r) && !rowSkipped(r) && kwTypeUnverified(r._origDataType))
            const typeWarn = unverified.length
                ? `\n\n⚠⚠ 警告：其中 ${unverified.length} 筆使用尚未經實測確認的資料型態（${_kwUnverifiedUsed(unverified.map(r => r._origDataType))}）。\n`
                  + `目前只有 ${_kwConfirmedNames()} 已確認；型態編號選錯會建出錯誤型態的點位，請先在 Kepware 確認對應的編號。`
                : ''
            if (!confirm(`確定要建立 ${s.willSend} 筆 Tag 到 Kepware？\nGateway：${_gwModeText()}${_sendNotes(s)}`
                + typeWarn)) return
            const body = gatewayBody(kwDerive)
            await _runGatewayTask(kwDerive, '/api/kw/execute', body, '建點', () => deriveKw(true))
        }

        function rowStatus(v) {
            if (!v) return 'warn'
            if (v.channel_exists && v.device_exists && v.group_exists) return 'ok'
            if (v.group_auto_create) return 'add'
            return 'warn'
        }

        // Step 4: PG Derive + Execute
        function newPgPreview() {
            return { data: [], groups: [], previous: {}, pendingOnly: false, loading: false, executing: false,
                result: null, collector: false, batchGroup: '', previewToken: '', routesToken: '' }
        }
        const pgDerive = reactive(newPgPreview())
        const scanGroups = ['high_freq', 'low_freq']
        const pgStatusText = status => ({ pending: '待寫入', done: '已寫入', failed: '寫入失敗', skip: '略過' })[status] || '—'
        const dbLabel = type => ({ postgresql: 'PostgreSQL', oracle: 'Oracle', auto: '自動判斷' })[type] || '—'

        // 同一組只有一個選擇。表格、逐點明細和送出內容都從這裡取值。
        const pgByKey = computed(() => {
            const checks = new Map(), chosen = new Map()
            for (const group of pgDerive.groups) {
                const option = group.options.find(o => o.target_table === group.selected)
                let reason = group.warning || (!group.tabname && '缺少 TagSystem 表名')
                if (!reason && pgDerive.collector) {
                    if (!group.options.length) reason = '查無可用的 Collector 對照'
                    else if (!option) reason = '請選擇 Collector 目標表'
                    else if (!option.endpoint_id || !option.job_id) reason = '缺少 Endpoint 或 Primary Job'
                }
                const check = { group, option, reason, moved: 0 }
                checks.set(group.key, check)
                if (!pgDerive.collector || reason) continue
                // Profile 表名可能有或沒有 Schema，同一底表不可選成兩個不同的目的地。
                const base = group.tabname.toLowerCase().split('.').pop()
                const first = chosen.get(base)
                if (!first) chosen.set(base, check)
                else if (routeKey(first.option.target_table) !== routeKey(option.target_table)) {
                    first.reason = check.reason = '同一表名只能選擇一個轉拋目的地'
                }
            }
            if (pgDerive.collector) {
                for (const row of pgDerive.data) {
                    const check = checks.get(row.mapping_key)
                    if (!check || check.reason) continue
                    const previous = routeKey(row.previous_target || '')
                    if (previous && previous !== routeKey(check.option.target_table)) {
                        check.moved++
                        const old = pgDerive.previous[previous]
                        if (!old?.job_id || old.warning) check.reason = `${row.previous_target} 無法確認原 Job，請先核對再移轉`
                    }
                    if (!scanGroups.includes(row.scan_group) || !row.tag_address) {
                        check.reason = `${row.tagname} 訂閱群組或 Job 地址有誤`
                    }
                }
            }
            return checks
        })
        const pgChecks = computed(() => Array.from(pgByKey.value.values()))
        const pgPending = computed(() => pgChecks.value.filter(c => c.reason))
        const pgRows = computed(() => pgDerive.pendingOnly ? pgPending.value : pgChecks.value)
        const pgMissing = computed(() => pgDerive.data.some(r => !pgByKey.value.has(r.mapping_key)))
        const pgInvalid = computed(() => pgMissing.value || pgPending.value.length > 0)
        const pgOption = row => pgByKey.value.get(row.mapping_key)?.option

        function applyScanGroup() {
            if (!scanGroups.includes(pgDerive.batchGroup)) return
            for (const r of pgDerive.data) r.scan_group = pgDerive.batchGroup
            pgDerive.batchGroup = ''
        }

        async function derivePg(keepResult = false) {
            const seq = ++previewRequest
            pgDerive.loading = true
            if (keepResult !== true) pgDerive.result = null
            pgDerive.previewToken = pgDerive.routesToken = ''
            pgDerive.data = []
            pgDerive.groups = []
            pgDerive.previous = {}
            pgDerive.pendingOnly = false
            pgDerive.batchGroup = ''
            try {
                const resp = await fetch('/api/pg/derive/pg', {
                    method: 'POST', headers: _headers(),
                    body: JSON.stringify({ pg_status: 'pending' }),
                })
                if (!resp.ok) throw new Error(await _respDetail(resp))
                const data = await resp.json()
                if (seq !== previewRequest) return
                pgDerive.previewToken = data.preview_token || ''
                pgDerive.routesToken = data.routes_token || ''
                pgDerive.groups = data.mapping_groups || []
                pgDerive.previous = data.previous_routes || {}
                pgDerive.collector = data.collector_enabled
                pgDerive.data = data.data || []
            } catch (e) { if (seq === previewRequest) alert('PG 推導失敗：' + e.message) }
            finally { if (seq === previewRequest) pgDerive.loading = false }
        }

        const pgStale = computed(() => !pgDerive.previewToken || (pgDerive.collector && !pgDerive.routesToken))

        const pgBlocked = computed(() => pgStale.value || jobs.running !== null || !pgDerive.data.length
            || pgInvalid.value || pgDerive.executing || pgDerive.loading)

        async function executePg() {
            if (pgBlocked.value) return
            const tables = pgChecks.value
            const scope = pgDerive.collector ? 'TagSystem 及 Collector' : 'TagSystem（Collector 未啟用）'
            const reused = pgDerive.data.filter(r => r.formal_status === 'done').length
            const moved = tables.reduce((sum, t) => sum + t.moved, 0)
            const transfer = moved ? `\n${moved} 筆會移轉目標表。若 Job 變更，原 Job 和新 Job 都須重載。` : ''
            const resume = reused && pgDerive.collector ? `\n其中 ${reused} 筆已寫入 TagSystem，只續作 Collector。` : ''
            const summary = tables.slice(0, 10).map(({ group, option }) => {
                const name = `${group.tabname}（${group.count} 點）`
                return pgDerive.collector
                    ? `${name} → ${option.target_table} · ${dbLabel(option.db_type)} · ${option.endpoint_id} / ${option.job_name}`
                    : name
            })
            if (tables.length > 10) summary.push(`其餘 ${tables.length - 10} 組請查看完整核對清單。`)
            if (!confirm(`確定將整批 ${pgDerive.data.length} 筆（${tables.length} 組）寫入 ${scope}？${resume}${transfer}\n\n${summary.join('\n')}`)) return
            const body = { ids: pgDerive.data.map(r => r.id), preview_token: pgDerive.previewToken }
            if (pgDerive.collector) {
                body.routes_token = pgDerive.routesToken
                body.collector = Object.fromEntries(pgDerive.data.map(r => [r.id, {
                    scan_group: r.scan_group, unit: r.unit, target_table: pgOption(r).target_table,
                }]))
            }
            const epoch = _taskEpoch
            pgDerive.executing = true; pgDerive.result = null
            try {
                const resp = await fetch('/api/pg/execute/pg', {
                    method: 'POST', headers: _headers(), body: JSON.stringify(body),
                })
                if (!resp.ok) throw new Error(await _respDetail(resp))
                const result = await resp.json()
                if (epoch !== _taskEpoch) return
                pgDerive.result = result
                jobs.targets = result.collector_targets || {}
                jobs.results = {}; jobs.selected = []
                if (importStep.value === 5) await loadJobs()
                await derivePg(true)
            } catch (e) {
                if (epoch === _taskEpoch) {
                    // 寫入失敗或回應中斷時可能已有部分成功，須重新確認可續作的點位。
                    pgDerive.previewToken = ''
                    pgDerive.result = { failed: true, message: e.message }
                }
            } finally { if (epoch === _taskEpoch) pgDerive.executing = false }
        }

        // Step 5: Scale
        const scaleDerive = reactive({
            data: [], loading: false, executing: false,
            delay: 1.1, batchSize: 50, batchPause: 5, task: _newTask(),
            notBuiltCount: 0,   // 本批中尚未在 Kepware 建點（tb_status != done）的筆數
            previewToken: '', derivedGw: undefined, derivedVer: 0,
        })
        const scaleRoute = computed(() => _routeSummary(scaleDerive.data))
        const scaleStale = computed(() => scaleDerive.data.length > 0
            && (!scaleDerive.previewToken || scaleDerive.derivedGw !== selectedGwId.value || scaleDerive.derivedVer !== routeDataVersion.value))

        function deriveScale(keepTask) {
            return deriveGateway(scaleDerive, '/api/pg/derive/scale',
                { scale_status: 'pending', enabled_only: true }, keepTask)
        }

        async function executeScale() {
            if (!scaleDerive.data.length || scaleDerive.executing || scaleDerive.loading
                || scaleStale.value || !validBatch(scaleDerive.batchSize)) return
            const s = scaleRoute.value
            if (!s.willSend) {
                alert('目前推導結果中沒有可送出的資料（全部無法判斷所屬 Gateway' + (selectedGwId.value ? '，或屬於其他 Gateway' : '') + '）。\n請確認各 Gateway 已同步結構，或到「設定 › Gateway 對應表」設定棟別/園區後重新推導。')
                return
            }
            if (!confirm(`確定要設定 ${s.willSend} 筆 Tag 的 Scale？\nGateway：${_gwModeText()}${_sendNotes(s)}`)) return
            const body = { ...gatewayBody(scaleDerive), enabled_only: true }
            await _runGatewayTask(scaleDerive, '/api/pg/execute/scale', body, 'Scale 設定', () => deriveScale(true))
        }

        // Step 6: Collector
        const collectorState = reactive({ testing: false, status: null, message: '' })

        async function testCollector() {
            collectorState.testing = true; collectorState.status = null
            try {
                const resp = await fetch('/api/collector/test', { headers: _headers() })
                if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail) }
                collectorState.status = 'ok'; collectorState.message = 'Collector DB 連線正常'
            } catch (e) {
                collectorState.status = 'error'; collectorState.message = '連線失敗: ' + e.message
            } finally { collectorState.testing = false }
        }

        function newJobsState() {
            return { list: [], targets: {}, routes: {}, results: {}, lastTest: null, selected: [],
                loading: false, error: '', running: null, legacy: false,
                shared: false, pendingWarnings: [], pendingVersions: {} }
        }
        const jobs = reactive(newJobsState())
        const jobForm = ref(null)
        let jobsRequest = 0, previewRequest = 0
        const routeKey = target => target.trim().toLowerCase()
        async function lookupJobs(targets) {
            const resp = await fetch('/api/collector/routes', {
                method: 'POST', headers: _headers(), body: JSON.stringify({ targets }),
            })
            if (!resp.ok) throw new Error(await _respDetail(resp))
            return resp.json()
        }

        const reloadPlan = computed(() => {
            const counts = new Map(), warnings = [...jobs.pendingWarnings]
            for (const [name, n] of Object.entries(jobs.targets)) {
                const route = jobs.routes[routeKey(name)]
                if (route?.job_id) counts.set(route.job_id, (counts.get(route.job_id) || 0) + n)
                else warnings.push(name + '（' + n + ' 筆）' + (route?.warning || '無法確認 Job'))
            }
            const rows = jobs.list.filter(j => j.enabled && j.role === 'primary')
                .map(j => ({ ...j, count: counts.get(j.id) || 0 }))
            if (jobs.legacy) rows.push({ id: 0, job_name: '單機 .env', endpoint_id: '—', count: 0 })
            return { rows, warnings }
        })

        async function loadJobs() {
            if (!canOperate.value || jobs.running !== null) return
            const seq = ++jobsRequest
            jobs.loading = true
            jobs.error = ''
            jobs.selected = []
            try {
                const data = await lookupJobs(Object.keys(jobs.targets))
                if (seq !== jobsRequest) return
                jobs.list = data.jobs
                if (jobs.lastTest && !jobs.list.some(j => j.id === jobs.lastTest.id && j.revision === jobs.lastTest.revision)) {
                    jobs.lastTest = null
                }
                jobs.routes = data.routes
                jobs.legacy = data.legacy_available
                jobs.shared = data.pending_targets != null
                jobs.pendingWarnings = data.pending_warnings || []
                jobs.pendingVersions = data.pending_versions || {}
                if (jobs.shared) {
                    // 全系統的待辦包含前幾批與其他使用者。空集合也須覆蓋舊批次。
                    jobs.targets = data.pending_targets
                    for (const j of reloadPlan.value.rows) {
                        if (j.count && jobs.results[j.id]?.success) delete jobs.results[j.id]
                    }
                }
                jobs.selected = reloadPlan.value.rows.filter(j => j.count && !jobs.results[j.id]?.success).map(j => j.id)
            } catch (e) {
                if (seq === jobsRequest) {
                    jobs.error = '載入 Job 失敗：' + e.message
                    jobs.list = []; jobs.routes = {}; jobs.legacy = false
                }
            } finally { if (seq === jobsRequest) jobs.loading = false }
        }

        function editJob(job = {}) {
            jobForm.value = { id: job.id, job_name: job.job_name || '', endpoint_id: job.endpoint_id || '',
                db_type: job.db_type || 'auto', reload_url: job.reload_url || '', token: '', enabled: job.enabled ?? true,
                description: job.description || '', role: job.role || 'primary', error: '', saving: false }
        }

        async function changeJob(form, remove = false) {
            if (remove && !confirm('確定刪除 Job「' + form.job_name + '」？Collector 對照表不會被修改。')) return
            const { id, error, saving, ...fields } = form
            const epoch = _taskEpoch
            if (!remove) form.saving = true
            try {
                const resp = await fetch('/api/collector/jobs' + (id ? '/' + id : ''), {
                    method: remove ? 'DELETE' : id ? 'PUT' : 'POST', headers: _headers(),
                    body: remove ? undefined : JSON.stringify(fields),
                })
                if (!resp.ok) throw new Error(await _respDetail(resp))
                if (epoch !== _taskEpoch) return
                jobForm.value = null
                delete jobs.results[id]
                if (pgDerive.collector) pgDerive.routesToken = ''
                await loadJobs()
            } catch (e) {
                if (remove) alert('刪除失敗：' + e.message)
                else form.error = e.message
            } finally { if (!remove) form.saving = false }
        }

        async function reloadCollector(single = null, test = false) {
            if (jobs.running !== null || jobs.loading || pgDerive.executing) return
            const rows = reloadPlan.value.rows.filter(j => single ? j.id === single.id : jobs.selected.includes(j.id))
            if (!rows.length || (test && (!single || !single.id || delState.executing))) return
            const prompt = test ? '測試會實際重載這支 Job 的全部訂閱，確定執行？'
                : '重載會更新整支 Job 的全部訂閱，確定 Reload 以下 Job？'
            if (!confirm(prompt + '\n' + rows.map(j => j.job_name + '（' + j.endpoint_id + '）'
                + (jobs.shared && !test ? ` 待重載 ${j.count} 筆` : '')).join('\n'))) return
            if (test) jobs.lastTest = null
            const epoch = _taskEpoch
            let refresh = false
            try {
                for (const j of rows) {
                    if (epoch !== _taskEpoch) break
                    jobs.running = j.id
                    const start = Date.now()
                    let result
                    try {
                        const resp = await fetch('/api/collector/reload', {
                            method: 'POST', headers: _headers(),
                            body: j.id ? JSON.stringify({
                                job_id: j.id, revision: j.revision, source: test ? 'test' : 'manual',
                                pending_version: test ? undefined : jobs.pendingVersions[j.id],
                            }) : undefined,
                        })
                        const data = await resp.json()
                        result = { ...data, success: resp.ok && data.success === true,
                            message: data.message || data.detail || 'WebUI HTTP ' + resp.status }
                    } catch (e) {
                        result = { success: false, message: '無法取得結果，請先確認 Job 日誌', elapsed_ms: Date.now() - start }
                    }
                    if (epoch !== _taskEpoch) break
                    if (test) {
                        jobs.lastTest = { ...result, id: j.id, revision: j.revision, name: j.job_name,
                            time: new Date().toLocaleTimeString('zh-TW', { hour12: false }) }
                    } else {
                        jobs.results[j.id] = result
                        if (result.success) {
                            jobs.selected = jobs.selected.filter(id => id !== j.id)
                            if (jobs.shared) refresh = true
                        }
                    }
                }
            } finally { if (epoch === _taskEpoch) jobs.running = null }
            if (refresh && epoch === _taskEpoch) await loadJobs()
        }
        // ── Delete Tab ──
        let deleteUploadSeq = 0
        const delState = reactive({
            fileName: null, totalRows: 0, uploadId: null, page: 0,
            executing: false, task: _newTask(), resultDry: true,
            delay: 1.1, batchSize: 50, batchPause: 5,
        })
        const deleteRows = computed(() => delState.task.summary?.details || [])
        const canDelete = computed(() => {
            const t = delState.task
            return delState.resultDry && !delState.executing && t.done && !t.cancelled
                && t.summary?.success > 0 && !t.summary.fail && !t.excluded?.blocked
                && t.gateway === selectedGwId.value && t.version === routeDataVersion.value
        })

        function handleDeleteFile(e) {
            const file = e.target.files[0]
            e.target.value = ''
            if (file) _uploadDeleteCSV(file)
        }

        function onDeleteDrop(e) {
            const file = e.dataTransfer.files[0]
            if (file) _uploadDeleteCSV(file)
        }

        async function _uploadDeleteCSV(file) {
            if (delState.executing) return
            const seq = ++deleteUploadSeq
            const epoch = _taskEpoch
            Object.assign(delState, { uploadId: null, fileName: null, task: _newTask(), resultDry: true, page: 0 })
            if (!file.name.toLowerCase().endsWith('.csv')) return alert('請上傳 .csv 檔案')
            const form = new FormData()
            form.append('file', file)
            try {
                const resp = await fetch('/api/csv/upload', { method: 'POST', headers: _authHeader(), body: form })
                if (!resp.ok) throw new Error(await _respDetail(resp))
                const data = await resp.json()
                if (seq !== deleteUploadSeq || epoch !== _taskEpoch) return
                delState.uploadId = data.upload_id; delState.fileName = data.filename
                delState.totalRows = data.total_rows
            } catch (e) {
                if (seq === deleteUploadSeq && epoch === _taskEpoch) alert('CSV 上傳失敗：' + e.message)
            }
        }

        async function executeDelete(dryRun) {
            if (!delState.uploadId || delState.executing || (!dryRun && !canDelete.value)) return
            const body = {
                upload_id: delState.uploadId, dry_run: dryRun, sync_only: true,
                delay: delState.delay, batch_size: delState.batchSize, batch_pause: delState.batchPause,
            }
            if (selectedGwId.value) body.gateway_id = selectedGwId.value
            if (!dryRun) {
                const count = delState.task.summary.success
                if (!confirm(`確定同步刪除或續作 ${count} 筆？\nGateway：${_gwModeText()}\n先核對各台 Kepware 的 Tag，再刪除 Collector 訂閱、Reload 對應 Job、刪除 Kepware Tag 與 PG 正式資料。此操作無法復原。`)) return
                body.preview_task_id = delState.task.id
            }
            delState.resultDry = dryRun
            delState.page = 0
            const running = _runGatewayTask(delState, '/api/kw/delete-batch', body, dryRun ? '預演' : '同步刪除', null)
            delState.task.gateway = selectedGwId.value
            delState.task.version = routeDataVersion.value
            await running
        }

        async function downloadDeleteTemplate() {
            try {
                const resp = await fetch('/api/templates/delete', { headers: _headers() })
                if (!resp.ok) { const e = await resp.json().catch(() => ({})); throw new Error(e.detail || `HTTP ${resp.status}`) }
                const blob = await resp.blob()
                const url = URL.createObjectURL(blob)
                const a = document.createElement('a')
                a.href = url
                a.download = 'template_delete.csv'
                a.click()
                URL.revokeObjectURL(url)
            } catch (e) { alert('下載失敗: ' + e.message) }
        }

        // ── Query Tab (Tags 正式表搜尋) ──
        const QUERY_FIELDS = [
            { key: 'tagname',     label: 'Tag Name' },
            { key: 'system',      label: 'System' },
            { key: 'site',        label: 'Site' },
            { key: 'bu',          label: 'BU' },
            { key: 'floor',       label: 'Floor' },
            { key: 'zone',        label: 'Zone' },
            { key: 'owner',       label: 'Owner' },
            { key: 'department',  label: 'Department' },
            { key: 'driver_type', label: 'Driver Type' },
            { key: 'node_name',   label: 'Node Name' },
            { key: 'tablename',   label: 'Table Name' },
            { key: 'description', label: 'Description' },
            { key: 'address',     label: 'Address' },
            { key: 'data_type',   label: 'Data Type' },
        ]
        const QUERY_OPS = [
            { key: 'contains',   label: '包含' },
            { key: 'equals',     label: '等於' },
            { key: 'starts_with',label: '開頭為' },
            { key: 'ends_with',  label: '結尾為' },
            { key: 'is_empty',   label: '為空' },
            { key: 'not_empty',  label: '不為空' },
        ]
        const dbQuery = reactive({
            conditions: [{ field: 'tagname', op: 'contains', value: '' }],
            logic: 'AND',
            page: 0,
            totalPages: 0,
            total: 0,
            loading: false,
            exporting: false,
            results: [],
            sqlPreview: '',
        })

        function addCondition() {
            if (dbQuery.conditions.length < 6)
                dbQuery.conditions.push({ field: 'tagname', op: 'contains', value: '' })
        }

        function removeCondition(i) {
            dbQuery.conditions.splice(i, 1)
            if (!dbQuery.conditions.length) addCondition()
        }

        async function searchTags(resetPage) {
            if (resetPage) dbQuery.page = 0
            dbQuery.loading = true
            try {
                const resp = await fetch('/api/pg/tags/search', {
                    method: 'POST', headers: _headers(),
                    body: JSON.stringify({
                        conditions: dbQuery.conditions,
                        logic: dbQuery.logic,
                        page: dbQuery.page,
                        page_size: 50,
                    }),
                })
                if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail) }
                const data = await resp.json()
                dbQuery.results = data.data
                dbQuery.total = data.total
                dbQuery.totalPages = data.total_pages
                dbQuery.sqlPreview = data.sql_preview || ''
            } catch (e) { alert('查詢失敗: ' + e.message) }
            finally { dbQuery.loading = false }
        }

        async function exportTags() {
            dbQuery.exporting = true
            try {
                const resp = await fetch('/api/pg/tags/export', {
                    method: 'POST', headers: _headers(),
                    body: JSON.stringify({ conditions: dbQuery.conditions, logic: dbQuery.logic }),
                })
                if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail) }
                const blob = await resp.blob()
                const url = URL.createObjectURL(blob)
                const a = document.createElement('a')
                a.href = url
                a.download = `tags_export_${Date.now()}.csv`
                a.click()
                URL.revokeObjectURL(url)
            } catch (e) { alert('匯出失敗: ' + e.message) }
            finally { dbQuery.exporting = false }
        }

        // ── IO Mapping ──
        const ioMapping = reactive({
            fileA: null, fileB: null, executing: false,
            mappingId: null, result: null, data: [], columns: [],
        })

        async function executeIoMapping() {
            if (!ioMapping.fileA || !ioMapping.fileB) return
            ioMapping.executing = true; ioMapping.result = null; ioMapping.data = []
            try {
                const form = new FormData()
                form.append('a_file', ioMapping.fileA)
                form.append('b_file', ioMapping.fileB)
                const headers = auth.token ? { 'Authorization': `Bearer ${auth.token}` } : {}
                const resp = await fetch('/api/io-mapping/execute', { method: 'POST', headers, body: form })
                if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail) }
                const r = await resp.json()
                ioMapping.mappingId = r.mapping_id; ioMapping.columns = r.columns
                ioMapping.data = r.data; ioMapping.result = { matched: r.matched, unmatched: r.unmatched, total: r.total }
            } catch (e) { alert('Mapping 失敗: ' + e.message) }
            finally { ioMapping.executing = false }
        }

        async function downloadIoMapping() {
            if (!ioMapping.mappingId) return
            try {
                const resp = await fetch(`/api/io-mapping/download/${ioMapping.mappingId}`, { headers: _headers() })
                if (!resp.ok) { const e = await resp.json().catch(() => ({})); throw new Error(e.detail || `HTTP ${resp.status}`) }
                const blob = await resp.blob()
                const url = URL.createObjectURL(blob)
                const a = document.createElement('a')
                a.href = url
                a.download = `IO_Mapping_Result_${ioMapping.mappingId}.csv`
                a.click()
                URL.revokeObjectURL(url)
            } catch (e) { alert('下載失敗: ' + e.message) }
        }

        // ── History ──
        const historyList = ref([])

        async function loadHistory() {
            try {
                const resp = await fetch('/api/history', { headers: _headers() })
                if (resp.ok) historyList.value = await resp.json()
            } catch (e) { console.error('載入歷史失敗:', e) }
        }

        // ── Settings: PG Connection ──
        const pgConn = reactive({ testing: false, status: '', statusText: '未連線' })

        async function testPgConn() {
            pgConn.testing = true
            try {
                const resp = await fetch('/api/pg/test', { headers: _headers() })
                if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail) }
                pgConn.status = 'connected'; pgConn.statusText = '已連線'
            } catch (e) {
                pgConn.status = 'error'; pgConn.statusText = '連線失敗: ' + e.message
            } finally { pgConn.testing = false }
        }

        // 設定用單一工作區，各入口都走同一份角色清單。
        const settingsSection = ref('pg')
        const settingsSections = computed(() => [
            { key: 'pg', label: 'PG 連線與參照表', path: 'M3 4h18v16H3z M3 10h18 M10 10v10' },
            { key: 'gateways', label: 'Kepware Gateway', path: 'M8 3h8v5H8z M2 16h7v5H2z M15 16h7v5h-7z M12 8v4 M5 16v-4h14v4' },
            { key: 'routes', label: 'Gateway 對應表', path: 'M9 6h12M9 12h12M9 18h12M3 5l1 1 2-2M3 11l1 1 2-2M3 17l1 1 2-2' },
            ...(canOperate.value ? [
                { key: 'jobs', label: 'Collector Job', path: 'M3 11a9 9 0 0 1 15-6l3 3m0-6v6h-6M21 13a9 9 0 0 1-15 6l-3-3m0 6v-6h6' },
            ] : []),
            ...(auth.role === 'admin' ? [
                { key: 'users', label: '使用者管理', path: 'M16 8a4 4 0 1 0-8 0 4 4 0 0 0 8 0M4 21v-2a8 6 0 0 1 16 0v2' },
                { key: 'logs', label: '操作日誌', path: 'M3 10A9 9 0 1 1 4.5 17M3 4v6h6M12 7v5l3 2' },
            ] : []),
        ])
        const settingsSearch = ref('')
        function openSettings(section = 'pg', refKey = '') {
            if (!auth.token || !settingsSections.value.some(item => item.key === section)) return
            settingsSection.value = section
            settingsSearch.value = ''
            activeTab.value = 'settings'
            if (section === 'pg' && refKey) loadRefTable(refKey)
            nextTick(() => document.querySelector('.settings-menu [aria-current="page"]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' }))
        }

        function searchSettings(rows, fields) {
            const term = settingsSearch.value.trim().toLowerCase()
            return term ? rows.filter(row => fields.some(field => String(row[field] ?? '').toLowerCase().includes(term))) : rows
        }
        const visibleGateways = computed(() => searchSettings(gwList.value, ['name', 'url', 'username', 'zone']))
        const visibleRoutes = computed(() => searchSettings(routeMap.list, ['match_value', 'gateway_name', 'match_type']))
        const visibleJobs = computed(() => searchSettings(jobs.list, ['job_name', 'endpoint_id', 'db_type', 'reload_url', 'role', 'description']))
        const visibleUsers = computed(() => searchSettings(userList.value, ['username', 'display_name', 'role']))

        // ── Settings: Reference Tables ──
        const refTables = [
            { key: 'tb-profiles', table: 'tb_device_profile', label: '目標表對照' },
            { key: 'units', table: 'collector_unit_map', label: '單位對照' },
            { key: 'locations', table: 'location_config', label: 'Location' },
            { key: 'ownerships', table: 'ownership_config', label: 'Ownership' },
            { key: 'devices', table: 'device_config', label: 'Device' },
            { key: 'systems', table: 'system_config', label: 'System' },
        ]
        const refData = reactive({})
        const activeRefTable = ref(null)
        const refTableCols = {
            locations: ['id', 'bu', 'site', 'zone'],
            ownerships: ['id', 'department', 'data_owner'],
            devices: ['id', 'device_name', 'driver_type', 'site', 'system_code'],
            systems: ['id', 'system_code', 'system_name'],
            'tb-profiles': ['id', 'name', 'description'],
            units: ['id', 'keyword', 'unit'],
        }
        const refLabels = {
            id: 'ID', bu: 'BU', site: '棟別', zone: '園區', department: '部門', data_owner: '資料負責人',
            device_name: '設備名稱', driver_type: '驅動類型', system_code: '系統代碼', system_name: '系統名稱',
            name: 'Device Profile', description: 'TagSystem 目標表', keyword: 'Tag 關鍵字', unit: '單位',
        }
        const refForm = reactive({ key: '', value: '', open: false, editing: false })
        const refList = reactive({ page: 1, size: 10, error: '', busy: false, saving: false })
        const refTitle = computed(() => refTables.find(t => t.key === activeRefTable.value)?.label)
        const refEditable = computed(() => canOperate.value && ['units', 'tb-profiles'].includes(activeRefTable.value))
        const refRows = computed(() => searchSettings(refData[activeRefTable.value] || [], refTableCols[activeRefTable.value]))
        const refPages = computed(() => Math.max(1, Math.ceil(refRows.value.length / refList.size)))
        const refPageRows = computed(() => refRows.value.slice((refList.page - 1) * refList.size, refList.page * refList.size))
        watch(settingsSearch, () => { refList.page = 1 })
        let refRequest = 0
        function editMapping(row = null) {
            if (!refEditable.value || refList.saving) return
            Object.assign(refForm, { open: true, editing: !!row,
                key: row?.keyword ?? row?.name ?? '', value: row?.unit ?? row?.description ?? '' })
            nextTick(() => document.querySelector('.settings-form input:not([readonly])')?.focus())
        }
        async function saveMapping() {
            const key = activeRefTable.value
            const name = refForm.key.trim(), value = refForm.value.trim()
            if (!refEditable.value || refList.saving || !name || !value) return
            const body = key === 'units' ? { keyword: name, unit: value } : { name, description: value }
            const seq = refRequest
            refList.saving = true
            try {
                const resp = await fetch(`/api/pg/ref/${key}`, {
                    method: 'POST', headers: _headers(), body: JSON.stringify(body),
                })
                if (!resp.ok) throw new Error(await _respDetail(resp))
                if (seq === refRequest) await loadRefTable(key)
            } catch (e) {
                if (seq === refRequest) alert('儲存失敗：' + e.message)
            } finally { if (seq === refRequest) refList.saving = false }
        }

        async function loadRefTable(key) {
            if (!auth.token || !refTables.some(t => t.key === key)) return
            const seq = ++refRequest
            Object.assign(refForm, { key: '', value: '', open: false, editing: false })
            if (activeRefTable.value !== key) {
                settingsSearch.value = ''
                refList.page = 1
            }
            activeRefTable.value = key
            Object.assign(refList, { busy: true, saving: false, error: '' })
            try {
                const resp = await fetch(`/api/pg/ref/${key}`, { headers: _headers() })
                if (!resp.ok) throw new Error(await _respDetail(resp))
                const rows = await resp.json()
                if (seq !== refRequest) return
                // 新舊環境的 Ownership 欄位分別為 owner 及 data_owner。
                refData[key] = key === 'ownerships'
                    ? rows.map(row => ({ ...row, data_owner: row.data_owner ?? row.owner }))
                    : rows
                refList.page = Math.min(refList.page, refPages.value)
            } catch (e) {
                if (seq === refRequest) refList.error = '載入參照表失敗，' + e.message
            } finally { if (seq === refRequest) refList.busy = false }
        }

        // 初次進入才查詢所需的表，快速切表或登出後忽略舊回應。
        watch([activeTab, settingsSection], ([tab, section]) => {
            if (tab === 'settings' && section === 'pg' && !activeRefTable.value) loadRefTable('tb-profiles')
        })
        watch(() => auth.token, () => {
            refRequest++
            settingsSection.value = 'pg'
            settingsSearch.value = ''
            Object.assign(refForm, { key: '', value: '', open: false, editing: false })
            Object.assign(refList, { page: 1, error: '', busy: false, saving: false })
        })

        async function deleteRefRow(key, row) {
            const table = refTables.find(t => t.key === key)?.table
            if (!table || !canOperate.value || refList.saving || activeRefTable.value !== key || row.id == null) return
            const fields = refTableCols[key].map(c => refLabels[c] + '：' + (row[c] ?? '—')).join('\n')
            if (!confirm(`確定刪除「${refTitle.value}」表中的這筆資料？此操作無法復原。\n\n${fields}`)) return
            const seq = refRequest
            refList.saving = true
            try {
                const resp = await fetch('/api/pg/ref/delete', {
                    method: 'POST', headers: _headers(),
                    body: JSON.stringify({ table, id: row.id }),
                })
                if (!resp.ok) throw new Error(await _respDetail(resp))
                const result = await resp.json()
                if (seq !== refRequest) return
                if (!result.success) alert('資料已不存在，將重新載入參照表。')
                await loadRefTable(key)
            } catch (e) {
                if (seq === refRequest) alert('刪除失敗，' + e.message)
            } finally { if (seq === refRequest) refList.saving = false }
        }

        // ── 作業佇列（各 Gateway 目前的佇列：第 0 個＝執行中，其後排隊中）──
        const TASK_TYPE_LABELS = { kw_execute: 'Step 3 建點', pg_execute_scale: 'Step 5 Scale', kw_delete: '批次刪除' }
        const queuePanel = reactive({ open: false, loading: false, data: [], error: '', note: '', updatedAt: '', cancelling: '' })
        let _queueTimer = null

        async function loadQueue(silent) {
            if (silent !== true) queuePanel.loading = true
            try {
                const resp = await fetch('/api/kw/queue', { headers: _headers() })
                if (!resp.ok) throw new Error(await _respDetail(resp))
                queuePanel.data = await resp.json()
                queuePanel.error = ''
                queuePanel.updatedAt = new Date().toLocaleTimeString('zh-TW', { hour12: false })
            } catch (e) { queuePanel.error = '讀取作業佇列失敗：' + e.message }
            finally { queuePanel.loading = false }
        }

        // 開著的時候每 2 秒自動更新一次，關閉或登出就停
        function openQueuePanel() {
            queuePanel.open = true; queuePanel.note = ''
            loadQueue()
            clearInterval(_queueTimer)
            _queueTimer = setInterval(() => loadQueue(true), 2000)
        }

        function closeQueuePanel() {
            queuePanel.open = false
            clearInterval(_queueTimer); _queueTimer = null
        }

        function queueStateText(t) { return t.position === 0 ? '執行中' : `排隊中（前面 ${t.position} 個）` }

        async function cancelQueuedTask(taskId) {
            if (queuePanel.cancelling) return
            if (!confirm(CANCEL_CONFIRM)) return
            queuePanel.cancelling = taskId; queuePanel.note = ''
            const r = await _cancelById(taskId)
            queuePanel.cancelling = ''
            if (r.ok) queuePanel.note = `已送出取消要求（任務 ${taskId}）；排隊中的會立即退出，執行中的會在處理完目前這筆後停止`
            else if (r.status === 409) queuePanel.note = `任務 ${taskId} 已結束`
            else queuePanel.note = `取消失敗：${r.detail}`
            await loadQueue(true)
        }

        // ── Settings: Gateway 對應表（棟別/園區 → Gateway）──
        const routeMap = reactive({
            list: [], unmappedSites: [], unmappedZones: [], loading: false, error: '',
            saving: false, formError: '', form: { type: 'site', value: '', gatewayId: null },
        })
        const routeValueInput = ref(null)

        async function loadRoutes() {
            routeMap.loading = true
            try {
                const resp = await fetch('/api/kw/routes', { headers: _headers() })
                if (!resp.ok) throw new Error(await _respDetail(resp))
                const d = await resp.json()
                routeMap.list = d.routes || []
                routeMap.unmappedSites = d.unmapped_sites || []
                routeMap.unmappedZones = d.unmapped_zones || []
                routeMap.error = ''
            } catch (e) { routeMap.error = '載入 Gateway 對應表失敗：' + e.message }
            finally { routeMap.loading = false }
        }

        // 新增或更新（同類型＋值已存在就改指向新的 Gateway）；僅 admin
        async function saveRoute() {
            const f = routeMap.form
            routeMap.formError = ''
            const value = (f.value || '').trim()
            if (!value) { routeMap.formError = '請輸入棟別或園區的值'; return }
            if (!f.gatewayId) { routeMap.formError = '請選擇對應的 Gateway'; return }
            routeMap.saving = true
            try {
                const resp = await fetch('/api/kw/routes', {
                    method: 'POST', headers: _headers(),
                    body: JSON.stringify({ match_type: f.type, match_value: value, gateway_id: f.gatewayId }),
                })
                if (!resp.ok) throw new Error(await _respDetail(resp))
                f.value = ''
                routeDataVersion.value++          // 對應表變了，已推導的路由可能過期
                await loadRoutes()
            } catch (e) { routeMap.formError = e.message }
            finally { routeMap.saving = false }
        }

        async function deleteRoute(r) {
            if (!confirm(`確定刪除這筆對應？\n${r.match_type === 'site' ? '棟別' : '園區'} ${r.match_value} → ${r.gateway_name}`)) return
            routeMap.formError = ''
            try {
                const resp = await fetch(`/api/kw/routes/${r.id}`, { method: 'DELETE', headers: _headers() })
                if (!resp.ok) throw new Error(await _respDetail(resp))
                routeDataVersion.value++
                await loadRoutes()
            } catch (e) { routeMap.formError = '刪除失敗：' + e.message }
        }

        // 把「尚未對應」的棟別/園區（或既有的一筆）帶進新增表單
        function pickRoute(type, value, gatewayId) {
            const f = routeMap.form
            f.type = type; f.value = value
            if (gatewayId) f.gatewayId = gatewayId
            else if (!f.gatewayId && gwList.value.length === 1) f.gatewayId = gwList.value[0].id
            routeMap.formError = ''
            nextTick(() => routeValueInput.value && routeValueInput.value.focus())
        }

        // ── Settings: User Management ──
        const userList = ref([])
        const showUserCreate = ref(false)
        const newUser = reactive({ username: '', password: '', displayName: '', role: 'operator' })

        async function loadUsers() {
            try {
                const resp = await fetch('/api/admin/users', { headers: _headers() })
                if (resp.ok) userList.value = await resp.json()
            } catch (e) { console.error('載入使用者失敗:', e) }
        }

        async function createUser() {
            if (!newUser.username || !newUser.password) { alert('帳號和密碼為必填'); return }
            try {
                const resp = await fetch('/api/admin/users', {
                    method: 'POST', headers: _headers(),
                    body: JSON.stringify({
                        username: newUser.username, password: newUser.password,
                        display_name: newUser.displayName, role: newUser.role,
                    }),
                })
                if (!resp.ok) { const e = await resp.json(); alert(e.detail || '建立失敗'); return }
                newUser.username = ''; newUser.password = ''; newUser.displayName = ''; newUser.role = 'operator'
                showUserCreate.value = false
                loadUsers()
            } catch (e) { alert(e.message) }
        }

        async function resetUserPw(id) {
            const pw = prompt('請輸入新密碼:')
            if (!pw) return
            try {
                const resp = await fetch(`/api/admin/users/${id}/reset-password`, {
                    method: 'POST', headers: _headers(),
                    body: JSON.stringify({ new_password: pw }),
                })
                if (!resp.ok) { const e = await resp.json().catch(() => ({})); throw new Error(e.detail || `HTTP ${resp.status}`) }
                alert('密碼已重設')
            } catch (e) { alert('重設失敗: ' + e.message) }
        }

        async function deleteUser(id) {
            if (!confirm('確定刪除此使用者？')) return
            try {
                const resp = await fetch(`/api/admin/users/${id}`, { method: 'DELETE', headers: _headers() })
                if (!resp.ok) { const e = await resp.json(); alert(e.detail || '刪除失敗'); return }
                loadUsers()
            } catch (e) { alert(e.message) }
        }

        // ── Settings: Activity Logs ──
        const logActions = {
            gateway_error: '作業失敗', gateway_warning: '未套用警告', execute_tb: '建點摘要',
            kw_group: '新增群組', kw_tags: '建點成功清單', execute_scale: 'Scale 摘要',
            collector_reload: 'Reload', execute_pg: '正式表寫入', delete_result: '下架結果',
            datatype_result: '型態作業結果', cancel_task: '取消任務', staging_import: '匯入暫存表',
        }
        function newLogQuery() {
            return { action: '', keyword: '', username: '', page: 1, size: 25, total: 0,
                loading: false, queried: false, error: '', rows: [] }
        }
        const actLogs = reactive(newLogQuery())
        let logRequest = 0

        function resetActivityLogs() {
            logRequest++
            Object.assign(actLogs, newLogQuery())
        }

        async function loadActivityLogs(page = 1) {
            if (auth.role !== 'admin' || !auth.token) return
            const seq = ++logRequest
            const q = actLogs
            const filters = { action: q.action || null, username: q.username.trim() || null,
                keyword: q.keyword.trim() || null }
            Object.assign(q, { loading: true, error: '', rows: [], total: 0, queried: true, page })
            try {
                const resp = await fetch('/api/admin/logs/query', {
                    method: 'POST', headers: _headers(),
                    body: JSON.stringify({ page, page_size: q.size, ...filters }),
                })
                if (!resp.ok) throw new Error('查詢日誌失敗（HTTP ' + resp.status + '）')
                const data = await resp.json()
                if (seq === logRequest) Object.assign(q, { rows: data.rows, total: data.total })
            } catch (e) {
                if (seq === logRequest) q.error = e.message || '查詢日誌失敗'
            } finally {
                if (seq === logRequest) q.loading = false
            }
        }

        function invalidateLogQuery() {
            logRequest++
            Object.assign(actLogs, { loading: false, queried: false, error: '', rows: [] })
        }

        function filterLogs(action = '') {
            actLogs.action = action
            loadActivityLogs()
        }

        function openTaskLogs(taskId) {
            if (auth.role !== 'admin') return
            resetActivityLogs()
            actLogs.keyword = 'task=' + taskId
            openSettings('logs')
            loadActivityLogs()
            nextTick(() => document.getElementById('activity-log')?.scrollIntoView({ block: 'start' }))
        }

        // ── Password Change ──
        const showPwDialog = ref(false)
        const pwForm = reactive({ old: '', new1: '', new2: '', msg: '', err: false })

        async function changePassword() {
            pwForm.msg = ''; pwForm.err = false
            if (!pwForm.new1) { pwForm.msg = '請輸入新密碼'; pwForm.err = true; return }
            if (pwForm.new1 !== pwForm.new2) { pwForm.msg = '兩次密碼不一致'; pwForm.err = true; return }
            try {
                const resp = await fetch('/api/user/change-password', {
                    method: 'POST', headers: _headers(),
                    body: JSON.stringify({ old_password: pwForm.old, new_password: pwForm.new1 }),
                })
                if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail || '變更失敗') }
                pwForm.msg = '密碼已變更'; pwForm.err = false
                pwForm.old = ''; pwForm.new1 = ''; pwForm.new2 = ''
            } catch (e) { pwForm.msg = e.message; pwForm.err = true }
        }

        // ── Chat Widget ──
        const chatBodyRef = ref(null)
        const chat = reactive({
            open: false,
            input: '',
            typing: false,
            messages: [],
            quickQuestions: [
                '如何新增一個 Kepware Gateway？',
                '建點流程有幾個步驟？',
                'Scale 設定的原始值範圍怎麼填？',
                '匯入 CSV 需要哪些欄位？',
            ],
        })

        const _chatReplies = {
            'gateway': 'Gateway 管理在「設定」頁籤 → Kepware Gateway 管理。點擊「新增 Gateway」填入名稱、URL、帳號密碼即可。建議先「測試」確認連線後再使用。',
            '建點': '建點流程共 6 步驟：① CSV 上傳 → ② 暫存表確認 → ③ Kepware 建點（選 Gateway + 同步結構 + 推導 + 執行）→ ④ PG Import → ⑤ Scale 設定 → ⑥ Collector Reload',
            'scale': 'Scale 欄位：\n• Raw Low / High：Kepware 原始 ADC 值（例如 0 ~ 65535）\n• Scaled Low / High：工程單位換算後的值（例如 0.0 ~ 100.0）\n• 類型：Linear（線性換算）',
            'csv': 'CSV 必要欄位：\n• tag_name：點位名稱（格式：site_floor_system_…）\n• site：廠區代碼\n• system_code：系統代碼\n• device_profile：設備描述\n\n選填：description、scale_enabled、scaling_raw_low/high 等',
        }

        async function chatSend(text) {
            const msg = (text || chat.input).trim()
            if (!msg) return
            chat.input = ''
            chat.messages.push({ role: 'user', content: msg, time: new Date().toLocaleTimeString('zh-TW', { hour12: false }) })
            chat.typing = true
            await nextTick()
            if (chatBodyRef.value) chatBodyRef.value.scrollTop = chatBodyRef.value.scrollHeight
            await new Promise(r => setTimeout(r, 600 + Math.random() * 400))
            const msgLower = msg.toLowerCase()
            let reply = '這個問題我需要更多資訊才能回答。請參考系統說明文件，或聯繫管理員。'
            for (const [key, val] of Object.entries(_chatReplies)) {
                if (msgLower.includes(key)) { reply = val; break }
            }
            chat.typing = false
            chat.messages.push({ role: 'assistant', content: reply, time: new Date().toLocaleTimeString('zh-TW', { hour12: false }) })
            await nextTick()
            if (chatBodyRef.value) chatBodyRef.value.scrollTop = chatBodyRef.value.scrollHeight
        }

        // ── Utilities ──
        function formatTime(ts) {
            if (!ts) return '—'
            return new Date(ts).toLocaleString('zh-TW')
        }

        function statusKind(status) {
            if (status === 'done') return 'ok'
            if (status === 'pending') return 'warn'
            if (status === 'failed') return 'err'
            if (status === 'skip') return 'muted'
            return 'muted'
        }

        // ── Init on login ──
        function _initAfterLogin() {
            loadGateways()
            loadRoutes()
            testPgConn()
            if (auth.role === 'admin') loadUsers()
        }

        // 切到設定頁時重新載入對應表，「尚未對應」清單才會反映剛改過的參照表
        watch(activeTab, (tab) => { if (tab === 'history' && auth.token) loadHistory() })
        watch(activeTab, (tab) => { if (tab === 'settings' && auth.token) { loadRoutes(); if (canOperate.value) loadJobs() } })

        if (auth.token) _initAfterLogin()

        return {
            auth, loginForm, doLogin, doLogout, clock,
            tabs, activeTab, overview, icon: window.KisArt.icon, navigate, dark, toggleTheme, apiHeaders: _authHeader,
            gwList, selectedGwId, selectedGw, gwForm, canOperate,
            loadGateways, saveGw, editGw, deleteGw, testGw,
            structureSync, syncStructure,
            importSteps, importStep,
            imp, handleFile, onDrop, importToStaging, resetUpload,
            staging, loadStaging, clearStaging, toggleStagingSelectAll, toggleStagingRow, deleteSelectedStaging,
            kwDerive, KW_DATA_TYPES, KW_DATA_TYPE_UNVERIFIED_TIP, kwTypeUnverified, kwTypeKnown, deriveKw, executeKw, saveAllKwOverrides, rowStatus,
            validBatch, kwBusy, kwDirty, pgStale, kwRoute, kwStale, scaleRoute, scaleStale, routeBlocked, rowSkipped, routeBadge,
            cancelTask, resumeTask,
            pgDerive, derivePg, executePg, pgBlocked, pgRows, pgPending, pgMissing, pgOption, pgStatusText, dbLabel, scanGroups, applyScanGroup,
            scaleDerive, deriveScale, executeScale,
            collectorState, testCollector, reloadCollector, jobs, jobForm, loadJobs, editJob, changeJob,
            reloadPlan,
            delState, deleteRows, canDelete, handleDeleteFile, onDeleteDrop, executeDelete, downloadDeleteTemplate,
            QUERY_FIELDS, QUERY_OPS, dbQuery, addCondition, removeCondition, searchTags, exportTags,
            ioMapping, executeIoMapping, downloadIoMapping,
            historyList, loadHistory,
            pgConn, testPgConn, openSettings, settingsSection, settingsSections, settingsSearch, clearGatewayForm: _resetGwForm,
            visibleGateways, visibleJobs, visibleRoutes, visibleUsers,
            refList, refRows, refPages, refPageRows, refEditable, editMapping, refTitle, refLabels,
            refTables, refData, activeRefTable, refTableCols, loadRefTable, deleteRefRow, refForm, saveMapping,
            queuePanel, TASK_TYPE_LABELS, openQueuePanel, closeQueuePanel, loadQueue, queueStateText, cancelQueuedTask,
            routeMap, routeValueInput, loadRoutes, saveRoute, deleteRoute, pickRoute,
            userList, showUserCreate, newUser, loadUsers, createUser, resetUserPw, deleteUser,
            actLogs, logActions, loadActivityLogs, resetActivityLogs, invalidateLogQuery, filterLogs, openTaskLogs,
            showPwDialog, pwForm, changePassword,
            chatBodyRef, chat, chatSend,
            formatTime, statusKind,
        }
    }
}).component('task-panel', TaskPanel).component('kis-dashboard', window.KisDashboard).mount('#app')
