<template>
  <div class="overview-page">
    <!-- 收盘后还没记快照：提示 + 补记入口（两个页面共用同一个组件）；全页只出现一次 -->
    <SnapshotReminder />

    <!-- ① 今天：唯一的大号数字是今日盈亏；总资产 + 校准降一级写在下面 / 右侧「要动手」 -->
    <section class="ov-section" data-section="today">
      <div class="ov-card pad">
        <div class="ov-today">
          <div class="ov-today-main">
            <p class="ov-eyebrow">今天 · 最近一个交易日</p>
            <div class="ov-lede-line">
              <span class="ov-lede num" :class="todayPnlTone" :title="todayPnlTitle">{{ todayPnlText }}</span>
              <span v-if="todayPnlPctText" class="ov-lede-meta num" :class="todayPnlTone">{{ todayPnlPctText }}</span>
              <span class="ov-lede-note">{{ todayPnlNote }}</span>
            </div>
            <div class="ov-total-line">
              <span class="ov-total-label">现在总资产</span>
              <span class="ov-total-value num" :title="formatMoney(dash.total_assets)">{{ formatMoney(dash.total_assets) }}</span>
            </div>
            <!-- 距上次校准 N 天 · 上次差额 Y 元；点开填实测总额，差额落成可见平差 -->
            <CalibrationHint />
            <div class="ov-hero-foot">
              <span class="ov-hero-ref" :title="`盘中估算，不入账 · ${formatMoney(todayContrib, 2, true)}`">
                盘中粗估 {{ formatMoney(todayContrib, 2, true) }}（不入账）
              </span>
            </div>
          </div>

          <div class="ov-today-side">
            <div v-if="todoItems.length" class="ov-todo-head">{{ todoItems.length }} 项要动手</div>
            <div v-if="!todoItems.length" class="ov-todo-empty">今天没有待办</div>
            <ul v-else class="ov-todo-list">
              <li v-for="item in todoItems" :key="item.key">
                <button type="button" class="ov-todo-item" @click="item.run()">
                  <span class="ov-todo-text">
                    <strong>{{ item.title }}</strong>
                    <small>{{ item.hint }}</small>
                  </span>
                  <span class="ov-todo-go">{{ item.action }}<ArrowUpRight :size="13" :stroke-width="2" /></span>
                </button>
              </li>
            </ul>
          </div>
        </div>
      </div>
    </section>

    <!-- ② 状态条：正常时一行灰字；有问题才变色并把具体项列出来（点了去运维页） -->
    <section class="ov-section" data-section="status">
      <div class="ov-status-bar" :class="'status-' + statusTone">
        <button type="button" class="ov-status-line" :title="statusTitle" @click="goTab('ops-backup')">
          <span class="ov-status-dot" aria-hidden="true"></span>
          <span class="ov-status-item">价格 <span class="num">{{ priceSyncText }}</span></span>
          <span class="ov-status-item">快照 <span class="num">{{ dash.latest_snapshot_date || '—' }}</span></span>
          <span class="ov-status-item">备份 <span class="num">{{ backupText }}</span></span>
          <span class="ov-status-item">{{ pipelineText }}</span>
        </button>
      </div>
    </section>

    <!-- ③ 资产：三个账本数字 + 一条结构色条（权益 / 防御 / 现金），百分比只在这里出现一次 -->
    <section class="ov-section" data-section="assets">
      <div class="ov-card">
        <div class="overview-metrics">
          <div class="ov-metric">
            <div class="ov-metric-label">持仓浮盈</div>
            <div class="ov-metric-value" :class="profitTone" :title="formatMoney(dash.total_profit, 2, true)">
              {{ formatMoney(dash.total_profit, 2, true) }}
            </div>
            <div class="ov-metric-sub">{{ holdingsCount }} 只 · 含分红 {{ formatMoney(dividendSum) }}</div>
          </div>
          <div class="ov-metric">
            <div class="ov-metric-label">全周期盈亏</div>
            <div class="ov-metric-value" :class="lifetimeTone" :title="formatMoney(dash.lifetime_profit, 2, true)">
              {{ formatMoney(dash.lifetime_profit, 2, true) }}
            </div>
            <div class="ov-metric-sub">摊薄成本口径，接近券商「累计盈亏」</div>
          </div>
          <div class="ov-metric">
            <div class="ov-metric-label">现金 + 存款</div>
            <div class="ov-metric-value" :title="formatMoney(cashAndBank)">{{ formatMoney(cashAndBank) }}</div>
            <div class="ov-metric-sub">银行 {{ formatMoney(dash.bank_balance) }} · 证券 {{ formatMoney(dash.securities_cash) }}</div>
          </div>
        </div>
        <button
          v-if="mixSegments.length"
          type="button"
          class="ov-mix"
          title="去「结构与目标」看偏离"
          aria-label="资产结构：去结构与目标"
          @click="goTab('allocation')"
        >
          <span
            v-for="seg in mixSegments"
            :key="seg.key"
            class="ov-mix-seg"
            :class="'mix-' + seg.key"
            :style="{ flexGrow: seg.pct }"
          >{{ seg.label }} {{ seg.pct.toFixed(1) }}%</span>
        </button>
      </div>
    </section>

    <!-- ④ 今日涨跌前 5：按涨跌幅绝对值排序，点击看全部 -->
    <section class="ov-section" data-section="movers">
      <div class="ov-card pad">
        <div class="ov-card-head">
          <h2 class="ov-h2">今日涨跌前 5</h2>
          <span class="ov-note">按涨跌幅绝对值 · 盘中粗估</span>
          <button type="button" class="ov-btn compact" @click="goTab('holdings')">
            <ArrowUpRight :size="14" :stroke-width="2" />
            全部明细
          </button>
        </div>

        <div v-if="!holdingsPreview.length" class="empty-hint" style="margin-bottom: 8px;">
          <strong>还没有持仓速览</strong>
          <span>录交易或拉取行情后这里会出现涨跌最大的标的。也可直接去明细页。</span>
          <el-button size="small" type="primary" plain @click="goTab('holdings')">去持仓明细</el-button>
        </div>
        <DataTable
          v-else
          :rows="holdingsPreview"
          row-key="code"
          empty-text="暂无持仓"
          label="持仓速览"
        >
          <el-table
            aria-label="持仓速览"
            :data="holdingsPreview"
            stripe
            size="small"
            class="holdings-table overview-holdings-table table-clickable"
            style="width: 100%"
            empty-text="暂无持仓"
            @row-click="onRowClick"
          >
            <el-table-column label="标的" min-width="168" fixed="left" align="left" header-align="left">
              <template #default="scope">
                <div class="asset-cell">
                  <div class="asset-cell-name">{{ scope.row.name }}</div>
                  <div class="asset-cell-code">{{ scope.row.code }} · {{ scope.row.category || '未分类' }}</div>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="最新价" min-width="96" align="right" header-align="right">
              <template #default="scope">
                <span class="num-cell">{{ formatMoney(scope.row.last_price || scope.row.price, 4) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="涨跌幅" min-width="96" align="right" header-align="right">
              <template #default="scope">
                <span class="num-cell" :class="toneOf(scope.row.change_pct)">
                  {{ scope.row.change_pct != null ? pctSigned(scope.row.change_pct) : '—' }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="今日贡献" min-width="112" align="right" header-align="right">
              <template #default="scope">
                <span class="num-cell" :class="toneOf(scope.row.day_contrib)">
                  {{ scope.row.day_contrib == null ? '—' : formatMoney(scope.row.day_contrib, 2, true) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="市值" min-width="112" align="right" header-align="right">
              <template #default="scope">
                <span class="num-cell">{{ formatMoney(Number(scope.row.quantity || 0) * Number(scope.row.last_price || 0)) }}</span>
              </template>
            </el-table-column>
          </el-table>

          <template #card="{ row }">
            <div class="m-card m-card-clickable" @click="onRowClick(row)">
              <div class="m-card-row">
                <div class="m-card-title">{{ row.name }}</div>
                <div class="m-card-val-main num-cell">
                  {{ formatMoney(Number(row.quantity || 0) * Number(row.last_price || 0)) }}
                </div>
              </div>
              <div class="m-card-row m-card-sub">
                <div>{{ row.code }} · {{ row.category || '未分类' }}</div>
                <div :class="toneOf(row.change_pct)" class="num-cell">
                  {{ row.change_pct != null ? pctSigned(row.change_pct) : '—' }}
                </div>
              </div>
              <div class="m-card-meta">
                <span>最新价 <span class="num-cell">{{ formatMoney(row.last_price || row.price, 4) }}</span></span>
                <span>贡献 <span class="num-cell" :class="toneOf(row.day_contrib)">{{ row.day_contrib == null ? '—' : formatMoney(row.day_contrib, 2, true) }}</span></span>
              </div>
            </div>
          </template>
        </DataTable>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted } from 'vue';
import { ArrowUpRight } from 'lucide-vue-next';
import SnapshotReminder from '../components/SnapshotReminder.vue';
import CalibrationHint from '../components/CalibrationHint.vue';
import DataTable from '../components/DataTable.vue';
import { useAppCtx } from '../composables/useAppCtx.js';
import { formatPercent } from '../utils/index.js';

const {
  dashboard,
  holdings,
  todaySnapshotDone,
  latestPriceStatusText,
  pendingTransactions,
  goPendingTransactions,
  marketSignals,
  holdingsDayRows,
  refreshMarket,
  showTransactions,
  formatMoney,
  holdingFloatProfit,
  goTab,
  allocationSummary,
  portfolioExpectedReturn,
  perfSummary,
  perfTodayPnl,
  perfLatestSnapshotDate,
  reconcileData,
  fetchReconcile,
  latestBackupText,
  backups,
  maintenanceStatus,
} = useAppCtx();

/** ref / computed / 裸值都兼容（测试里挂载这些 view 时 ctx 可能是裸值） */
const unwrap = (v) => (v && typeof v === 'object' && 'value' in v ? v.value : v);
const dash = computed(() => unwrap(dashboard) || {});
const snapshotDone = computed(() => !!unwrap(todaySnapshotDone));
const perfToday = computed(() => unwrap(perfTodayPnl) || null);
const perfLoaded = computed(() => !!unwrap(perfSummary));

function pctSigned(value, digits = 2) {
  if (value === null || value === undefined || value === '') return '—';
  const n = Number(value);
  if (!Number.isFinite(n)) return '—';
  return `${n >= 0 ? '+' : ''}${n.toFixed(digits)}%`;
}

function toneOf(value) {
  if (value === null || value === undefined || value === '') return '';
  return Number(value) >= 0 ? 'up' : 'down';
}

const holdingsCount = computed(() => {
  const fromDash = dash.value.holdings_count;
  if (fromDash !== null && fromDash !== undefined && fromDash !== '') return Number(fromDash) || 0;
  const list = holdings?.value ?? holdings ?? [];
  return Array.isArray(list) ? list.length : 0;
});

/** 持仓速览：按今日涨跌幅绝对值降序，最多 5 只 */
const holdingsPreview = computed(() => {
  const list = holdings?.value ?? holdings ?? [];
  if (!Array.isArray(list)) return [];
  const dayMap = {};
  const dRows = unwrap(holdingsDayRows) || [];
  if (Array.isArray(dRows)) {
    dRows.forEach((r) => { if (r?.code) dayMap[r.code] = r; });
  }

  return [...list]
    .map((r) => {
      const d = dayMap[r.code] || {};
      return {
        ...r,
        _mv: Number(r.quantity || 0) * Number(r.last_price || 0),
        change_pct: d.change_pct ?? r.change_pct ?? null,
        day_contrib: d.day_contrib ?? r.day_contrib ?? null,
      };
    })
    .sort((a, b) => {
      const aAbs = a.change_pct != null ? Math.abs(Number(a.change_pct)) : -1;
      const bAbs = b.change_pct != null ? Math.abs(Number(b.change_pct)) : -1;
      if (bAbs !== aAbs) return bAbs - aAbs;
      return b._mv - a._mv;
    })
    .slice(0, 5);
});

/** 累计分红（持仓表 total_dividend 之和） */
const dividendSum = computed(() => {
  const list = holdings?.value ?? holdings ?? [];
  if (!Array.isArray(list) || !list.length) return null;
  return list.reduce((sum, row) => sum + Number(row?.total_dividend || 0), 0);
});

const todayContrib = computed(() => {
  const sig = marketSignals?.value ?? marketSignals ?? {};
  return Number(sig.today_contrib_estimate || 0);
});

const cashAndBank = computed(() => {
  const d = dash.value;
  return Number(d.securities_cash || 0) + Number(d.bank_balance || 0);
});

const summary = computed(() => allocationSummary?.value ?? allocationSummary ?? {});

/** 结构比例堆叠色条（权益 / 防御 / 现金） */
const mixSegments = computed(() => {
  const s = summary.value;
  const eq = Number(s.equityRatio || 0);
  const def = Number(s.defensiveRatio || 0);
  const total = Number(dash.value.total_assets || 0);
  if (!(total > 0) && eq <= 0 && def <= 0) return [];
  const cash = Math.max(0, 100 - eq - def);
  return [
    { key: 'equity', label: '权益', pct: eq },
    { key: 'defensive', label: '防御', pct: def },
    { key: 'cash', label: '现金+存款', pct: cash },
  ].filter((x) => x.pct > 0.05);
});

const profitTone = computed(() => (Number(dash.value.total_profit || 0) >= 0 ? 'up' : 'down'));
const lifetimeTone = computed(() => (Number(dash.value.lifetime_profit || 0) >= 0 ? 'up' : 'down'));

const pendingCount = computed(() => {
  const d = dash.value;
  const fromDash = Number(d.pending_count || 0);
  if (fromDash) return fromDash;
  const rows = unwrap(pendingTransactions);
  return Array.isArray(rows) ? rows.length : 0;
});

/** 最新一次成功同步价的时间 */
const priceSyncText = computed(() => {
  const d = dash.value;
  const raw = d.last_price_sync_at || d.latest_price_updated_at;
  if (!raw) return '—';
  const s = String(raw).replace('T', ' ');
  const m = s.match(/^\d{4}-(\d{2}-\d{2})[ ](\d{2}:\d{2})/);
  return m ? `${m[1]} ${m[2]}` : s.slice(0, 16);
});

const maintenance = computed(() => unwrap(maintenanceStatus) || {});

const backupText = computed(() => {
  const v = unwrap(latestBackupText);
  if (v != null && v !== '') return String(v);
  const at = maintenance.value.latest_backup_at;
  return at ? String(at).replace('T', ' ').slice(0, 16) : '—';
});

const heartbeats = computed(() => {
  const jobs = Array.isArray(maintenance.value?.heartbeats?.jobs)
    ? maintenance.value.heartbeats.jobs
    : [];
  return jobs.map((row) => {
    let tone = 'ok';
    if (row.level === 'overdue' || row.level === 'never') tone = 'danger';
    else if (row.level === 'due') tone = 'warn';
    return { ...row, tone };
  });
});

const pipelineText = computed(() => {
  const hbs = heartbeats.value;
  const bad = hbs.filter((h) => h.tone === 'danger').length;
  if (bad > 0) return `${bad} 条流水线逾期`;
  const warn = hbs.filter((h) => h.tone === 'warn').length;
  if (warn > 0) return `${warn} 条流水线接近逾期`;
  if (dash.value.price_stale) return '价格偏旧';
  return '流水线正常';
});

const statusTone = computed(() => {
  const hbs = heartbeats.value;
  if (hbs.some((h) => h.tone === 'danger')) return 'danger';
  if (hbs.some((h) => h.tone === 'warn') || dash.value.price_stale) return 'warn';
  return 'ok';
});

const statusTitle = computed(() => {
  return `价格同步：${priceSyncText.value} · 资产快照：${dash.value.latest_snapshot_date || '—'} · 备份：${backupText.value} · 点击去运维管理`;
});

// ------------------------------------------------------- ① 今天：盈亏口径
const todayPnlTone = computed(() => {
  const row = perfToday.value;
  if (!row || row.change == null) return '';
  return Number(row.change) >= 0 ? 'up' : 'down';
});

const todayPnlText = computed(() => {
  const row = perfToday.value;
  if (!row || row.change == null) return '—';
  return formatMoney(row.change, 2, true);
});

const todayPnlPctText = computed(() => {
  const row = perfToday.value;
  if (!row || row.change == null || row.pct == null) return '';
  return formatPercent(Number(row.pct), 2);
});

const todayPnlTitle = computed(() => {
  const row = perfToday.value;
  if (!row || row.change == null) return '没有可用的今日口径（不估算）';
  const pctText = row.pct != null ? ` · ${formatPercent(Number(row.pct), 2)}` : '';
  return `今日盈亏 ${formatMoney(row.change, 2, true)}${pctText}`;
});

const todayPnlNote = computed(() => {
  const row = perfToday.value;
  if (row && row.change != null) {
    if (row.stale && row.daysGap != null && row.baseDate) {
      return `基准 ${row.baseDate}（跨 ${row.daysGap} 天，不一定是上一交易日）`;
    }
    if (row.closed) return row.prevDate ? `已收盘 · 较 ${row.prevDate}` : '已收盘 · 今日快照';
    return row.baseDate ? `盘中口径 · 基准 ${row.baseDate}` : '未收盘，盘中口径';
  }
  if (!perfLoaded.value) return '收益数据未加载，进「收益分析」就有数';
  const latest = unwrap(perfLatestSnapshotDate);
  if (snapshotDone.value) {
    return latest ? `今日快照已记录（${latest}）` : '今日快照已记录';
  }
  return '拿不到今日口径（快照断档），不估算';
});

const reconcileRecord = computed(() => unwrap(reconcileData) || null);

/** 待办：只收「需要你动手」的事 */
const todoItems = computed(() => {
  const list = [];
  const d = dash.value;

  const pendingAmount = Number(d.pending_purchase || 0);
  if (pendingAmount > 0) {
    list.push({
      key: 'pending',
      title: `${pendingCount.value} 笔申购在途，金额 ${formatMoney(pendingAmount)}`,
      hint: '成交后记得确认入账',
      action: '查看在途',
      run: () => {
        if (typeof goPendingTransactions === 'function') goPendingTransactions();
        else if (typeof goTab === 'function') goTab('transactions');
      },
    });
  }

  if (!snapshotDone.value) {
    list.push({
      key: 'snapshot',
      title: `今日快照未记录（最新 ${d.latest_snapshot_date || '暂无'}）`,
      hint: '逐日收益靠它，补一条再收工',
      action: '去收益与快照',
      run: () => {
        if (typeof goTab === 'function') goTab('performance');
      },
    });
  }

  if (!reconcileRecord.value) {
    list.push({
      key: 'reconcile',
      title: '还没做过人工对账',
      hint: '每周对照券商实际余额录一次',
      action: '去对账',
      run: () => {
        if (typeof goTab === 'function') goTab('performance');
      },
    });
  }

  if (d.price_stale) {
    const priceText = unwrap(latestPriceStatusText) || '同步一次最新价';
    list.push({
      key: 'price',
      title: `最新价偏旧：${priceText}`,
      hint: '同步后持仓浮盈才是今天的',
      action: '去持仓明细',
      run: () => {
        if (typeof goTab === 'function') goTab('holdings');
      },
    });
  }

  return list;
});

async function refreshOverview() {
  const jobs = [];
  if (typeof refreshMarket === 'function') jobs.push(refreshMarket());
  if (typeof fetchReconcile === 'function' && !reconcileRecord.value) jobs.push(fetchReconcile());
  if (jobs.length) await Promise.all(jobs);
}

function onRowClick(row) {
  if (typeof showTransactions === 'function') showTransactions(row);
}

onMounted(() => {
  refreshOverview();
});
</script>

<style scoped>
.overview-page {
  color: var(--app-text);
  font-feature-settings: "cv01", "ss03";
}

.num {
  font-family: ui-monospace, "SF Mono", Menlo, Consolas, "Roboto Mono", monospace;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.02em;
}

.ov-section { margin-bottom: 20px; }
.ov-section:last-child { margin-bottom: 0; }

.ov-card {
  background: var(--app-surface);
  border: 1px solid var(--app-border);
  border-radius: 16px;
  box-shadow: var(--app-shadow-sm);
  overflow: hidden;
}
.ov-card.pad { padding: 20px 22px; }

.ov-btn {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 34px;
  padding: 0 12px;
  border-radius: 8px;
  border: 1px solid var(--app-border);
  background: var(--app-header-btn-bg);
  color: var(--app-header-btn-text);
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease, transform 0.15s ease;
}
.ov-btn:hover {
  background: var(--app-header-btn-hover);
  border-color: color-mix(in srgb, var(--app-border) 65%, var(--app-muted));
}
.ov-btn:active { transform: translateY(1px); }
.ov-btn.compact { height: 30px; padding: 0 10px; }

.up { color: var(--app-up); }
.down { color: var(--app-down); }
.warn { color: var(--app-warn); }

/* ① 今天：左右两栏，主数字突出 */
.ov-today {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 24px;
  align-items: start;
}
.ov-today-main { min-width: 0; }
.ov-today-side {
  min-width: 0;
  border-left: 1px solid var(--app-hairline);
  padding-left: 24px;
}
.ov-eyebrow {
  margin: 0 0 10px;
  font-size: 12px;
  font-weight: 600;
  color: var(--app-soft);
}
.ov-lede-line {
  display: flex;
  align-items: baseline;
  gap: 12px;
  flex-wrap: wrap;
}
.ov-lede {
  font-size: 34px;
  line-height: 1.15;
  font-weight: 700;
  letter-spacing: -0.02em;
}
.ov-lede-meta { font-size: 13px; font-weight: 500; color: var(--app-muted); }
.ov-lede-note { font-size: 13px; font-weight: 500; color: var(--app-muted); }

.ov-total-line {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-top: 10px;
  font-size: 14px;
}
.ov-total-label {
  font-size: 12.5px;
  color: var(--app-muted);
}
.ov-total-value {
  font-size: 17px;
  font-weight: 650;
  color: var(--app-text);
}

.ov-hero-foot {
  display: flex;
  gap: 18px;
  flex-wrap: wrap;
  margin-top: 10px;
  font-size: 12px;
  color: var(--app-soft);
}
.ov-hero-ref { white-space: nowrap; }

/* 待办 */
.ov-todo-head {
  font-size: 12px;
  font-weight: 600;
  color: var(--app-warn);
  margin-bottom: 10px;
}
.ov-todo-empty { font-size: 13px; color: var(--app-soft); }
.ov-todo-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 8px;
}
.ov-todo-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 11px 13px;
  border-radius: 10px;
  border: 1px solid transparent;
  background: var(--app-warn-soft);
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, transform 0.15s ease;
}
.ov-todo-item:hover {
  border-color: color-mix(in srgb, var(--app-warn) 40%, transparent);
}
.ov-todo-text { min-width: 0; flex: 1 1 auto; }
.ov-todo-text strong {
  display: block;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--app-text);
}
.ov-todo-text small {
  display: block;
  margin-top: 2px;
  font-size: 12px;
  color: var(--app-muted);
}
.ov-todo-go {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--app-warn);
  white-space: nowrap;
}

/* ② 状态条：极简一行 */
.ov-status-bar {
  display: flex;
  align-items: center;
  padding: 6px 14px;
  border-radius: 8px;
  background: var(--app-bg-soft, rgba(125, 125, 125, 0.05));
  border: 1px solid var(--app-hairline);
  font-size: 12px;
  color: var(--app-muted);
}
.ov-status-bar.status-warn {
  background: var(--app-warn-soft);
  color: var(--app-warn);
  border-color: color-mix(in srgb, var(--app-warn) 30%, transparent);
}
.ov-status-bar.status-danger {
  background: var(--app-down-soft);
  color: var(--app-down);
  border-color: color-mix(in srgb, var(--app-down) 30%, transparent);
}
.ov-status-line {
  display: inline-flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  background: transparent;
  border: none;
  padding: 0;
  font: inherit;
  color: inherit;
  cursor: pointer;
}
.ov-status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--app-up);
}
.status-warn .ov-status-dot { background: var(--app-warn); }
.status-danger .ov-status-dot { background: var(--app-down); }
.ov-status-item { display: inline-flex; align-items: center; gap: 4px; }

/* ③ 资产：三个数字一行 + 色条 */
.overview-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
[data-section="assets"] .overview-metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.ov-metric {
  padding: 18px 22px;
  min-width: 0;
  border-left: 1px solid var(--app-hairline);
}
.ov-metric:first-child { border-left: 0; }
.ov-metric-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--app-muted);
  margin-bottom: 7px;
}
.ov-metric-value {
  font-family: ui-monospace, "SF Mono", Menlo, Consolas, "Roboto Mono", monospace;
  font-size: 21px;
  font-weight: 650;
  letter-spacing: -0.03em;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ov-metric-sub {
  margin-top: 5px;
  font-size: 12px;
  color: var(--app-soft);
}

/* 结构比例条 */
.ov-mix {
  width: 100%;
  display: flex;
  height: 24px;
  border: 0;
  padding: 0;
  background: transparent;
  cursor: pointer;
  border-top: 1px solid var(--app-hairline);
  overflow: hidden;
}
.ov-mix-seg {
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 600;
  color: #fff;
  white-space: nowrap;
  overflow: hidden;
  transition: opacity 0.15s ease;
}
.ov-mix-seg:hover { opacity: 0.88; }
.mix-equity { background: #3b5998; }
.mix-defensive { background: #17a2b8; }
.mix-cash { background: #6c757d; }

/* ④ 今日涨跌前 5 */
.ov-card-head {
  display: flex;
  align-items: baseline;
  gap: 12px;
  margin-bottom: 14px;
}
.ov-h2 { margin: 0; font-size: 15px; font-weight: 650; color: var(--app-text); }
.ov-note { font-size: 12px; color: var(--app-soft); margin-right: auto; }

.overview-holdings-table {
  --el-table-bg-color: transparent;
  --el-table-tr-bg-color: transparent;
  --el-table-header-bg-color: transparent;
  --el-table-row-hover-bg-color: color-mix(in srgb, var(--app-bg0) 45%, transparent);
  --el-table-border-color: var(--app-hairline);
  --el-table-text-color: var(--app-text);
  --el-table-header-text-color: var(--app-muted);
  background: transparent !important;
  color: var(--app-text);
}
.overview-holdings-table :deep(.el-table__inner-wrapper::before),
.overview-holdings-table :deep(.el-table__border-left-patch) {
  background: transparent;
}
.overview-holdings-table :deep(th.el-table__cell),
.overview-holdings-table :deep(td.el-table__cell) {
  background: transparent !important;
}
.overview-holdings-table :deep(.el-table__cell) {
  padding-top: 8px;
  padding-bottom: 8px;
}
.overview-holdings-table :deep(.asset-cell-name) { color: var(--app-text); }
.overview-holdings-table :deep(.asset-cell-code) { color: var(--app-soft); }
.overview-holdings-table :deep(.num-cell) { color: var(--app-text); }
.overview-holdings-table :deep(.el-table__empty-text) { color: var(--app-soft); }

@media (max-width: 1100px) {
  [data-section="assets"] .overview-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  [data-section="assets"] .ov-metric:nth-child(odd) { border-left: 0; }
  [data-section="assets"] .ov-metric:nth-child(n + 3) { border-top: 1px solid var(--app-hairline); }
  .ov-today { grid-template-columns: minmax(0, 1fr); }
  .ov-today-side {
    border-left: 0;
    padding-left: 0;
    border-top: 1px solid var(--app-hairline);
    padding-top: 18px;
  }
}
@media (max-width: 640px) {
  [data-section="assets"] .overview-metrics { grid-template-columns: minmax(0, 1fr); }
  [data-section="assets"] .ov-metric + .ov-metric {
    border-left: 0;
    border-top: 1px solid var(--app-hairline);
  }
  .ov-lede { font-size: 28px; }
  .ov-metric { padding: 14px 18px; }
  .ov-card.pad { padding: 16px 18px; }
}
@media (prefers-reduced-motion: reduce) {
  .ov-btn,
  .ov-todo-item,
  .ov-mix-seg { transition: none; }
}

.overview-page :deep(.empty-hint) {
  background: color-mix(in srgb, var(--app-surface) 88%, var(--app-bg0));
  border-color: var(--app-border);
  color: var(--app-muted);
}
.overview-page :deep(.empty-hint strong) { color: var(--app-text); }
</style>