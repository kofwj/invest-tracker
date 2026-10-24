<template>
  <PageShell>
    <template #actions>
      <el-tag type="info" effect="plain">总资产 {{ formatMoney(dashboard.total_assets) }}</el-tag>
      <el-button size="small" :loading="allocationStoryLoading || disciplineLoading" @click="refreshAll">刷新诊断</el-button>
      <el-button size="small" @click="openPolicyDialog">调整参数</el-button>
      <el-button size="small" type="primary" :loading="draftsGenerating" @click="onGenerateDrafts">建议→草稿</el-button>
    </template>

    <!-- 结构速览带：一眼看清权益/防守/现金占比 -->
    <div class="alloc-mix-strip" role="progressbar" aria-label="大类资产实际占比分布">
      <div
        class="alloc-mix-seg is-equity"
        :style="{ width: `${Math.max(Number(displayEquityPct || 0), 0)}%` }"
        :title="`权益类 ${Number(displayEquityPct || 0).toFixed(1)}%`"
      >
        <span v-if="Number(displayEquityPct || 0) >= 12" class="mix-seg-text">权益 {{ Number(displayEquityPct || 0).toFixed(0) }}%</span>
      </div>
      <div
        class="alloc-mix-seg is-defensive"
        :style="{ width: `${Math.max(Number(displayDefensivePct || 0), 0)}%` }"
        :title="`防守类 ${Number(displayDefensivePct || 0).toFixed(1)}%`"
      >
        <span v-if="Number(displayDefensivePct || 0) >= 12" class="mix-seg-text">防守 {{ Number(displayDefensivePct || 0).toFixed(0) }}%</span>
      </div>
      <div
        class="alloc-mix-seg is-cash"
        :style="{ width: `${Math.max(100 - Number(displayEquityPct || 0) - Number(displayDefensivePct || 0), 0)}%` }"
        :title="`现金/其他 ${(100 - Number(displayEquityPct || 0) - Number(displayDefensivePct || 0)).toFixed(1)}%`"
      >
        <span v-if="(100 - Number(displayEquityPct || 0) - Number(displayDefensivePct || 0)) >= 12" class="mix-seg-text">其他</span>
      </div>
    </div>

    <!-- 四个数：一行、发丝线分格（新版排版） -->
    <div class="app-stat-row cols-4">
      <div class="app-stat-cell">
        <div class="k">权益资产占比</div>
        <div class="v" :class="equityTone" :title="`${Number(displayEquityPct).toFixed(1)}%`">{{ Number(displayEquityPct).toFixed(1) }}%</div>
      </div>
      <div class="app-stat-cell">
        <div class="k">防守占比</div>
        <div class="v" :title="`${Number(displayDefensivePct).toFixed(1)}%`">{{ Number(displayDefensivePct).toFixed(1) }}%</div>
      </div>
      <div class="app-stat-cell">
        <div class="k">组合预计年化</div>
        <div class="v">{{ Number(portfolioExpectedReturn || 0).toFixed(2) }}%</div>
      </div>
      <div class="app-stat-cell">
        <div class="k">需关注问题</div>
        <div class="v" :class="issueWarnCount ? 'warn' : 'ok'">{{ String(issueWarnCount) }}</div>
      </div>
    </div>

    <el-tabs v-model="seg">
      <el-tab-pane name="overview" label="看现状">
        <el-card shadow="never" class="story-hero merge-card" v-loading="allocationStoryLoading">
          <div class="story-hero-head">
            <div>
              <div class="story-kicker">配置结论</div>
              <div class="story-headline">{{ storyHeadline }}</div>
            </div>
            <el-tag :type="severityTagType" effect="light">{{ severityLabel }}</el-tag>
          </div>
          <ul v-if="storyBullets.length" class="story-bullets">
            <li v-for="(b, i) in storyBullets" :key="i">{{ b }}</li>
          </ul>
        </el-card>

        <div class="merge-grid">
          <!-- 左：结构 -->
          <section class="merge-pane">
            <div class="merge-pane-title">当前结构</div>

            <el-row :gutter="12" style="margin-bottom: 12px;">
              <el-col :span="12">
                <el-card shadow="never" header="大类资产结构">
                  <div id="allocationChart" class="chart-container"></div>
                </el-card>
              </el-col>
              <el-col :span="12">
                <el-card shadow="never" header="细分类别占比">
                  <div id="categoryChart" class="chart-container"></div>
                </el-card>
              </el-col>
            </el-row>

            <el-card shadow="never" class="merge-card" header="配置健康检查">
              <div class="allocation-risk-list">
                <div v-for="item in (allocationHealth || [])" :key="item.label" class="allocation-risk-item">
                  <div class="allocation-risk-head">
                    <span>{{ item.label }}</span>
                    <el-tag :type="item.type" effect="light">{{ item.status }}</el-tag>
                  </div>
                  <div class="risk-text">{{ item.text }}</div>
                </div>
                <el-empty v-if="!(allocationHealth || []).length" description="诊断加载中或暂无数据" :image-size="48" />
              </div>
            </el-card>

            <el-card v-if="story?.liquidity" shadow="never" class="merge-card" header="流动性（30 天）">
                <div class="risk-text">{{ story?.liquidity?.text || '加载中…' }}</div>
                <div class="liq-metrics" v-if="story?.liquidity">
                  <span>证券现金 {{ formatMoney(story.liquidity.securities_cash) }}</span>
                  <span>近端存款 {{ formatMoney(story.liquidity.deposit_due_30d_amount) }}</span>
                  <span>可挪约 {{ formatMoney(story.liquidity.deployable_30d) }}</span>
                </div>
            </el-card>

            <el-card shadow="never" class="merge-card">
              <template #header>
                <div>
                  <div class="section-title">权益情景粗估</div>
                  <div class="hint">假设粗估，不是预测：只动权益市值，固收/存款/现金不变</div>
                </div>
              </template>
              <DataTable :rows="storyScenarios" row-key="label" empty-text="暂无" label="权益情景粗估">
              <el-table :data="storyScenarios" size="small" stripe empty-text="暂无" aria-label="权益情景粗估">
                <el-table-column prop="label" label="情景" min-width="120" />
                <el-table-column label="粗估盈亏" min-width="110" align="right" header-align="right">
                  <template #default="s">
                    <span class="num-cell" :class="Number(s.row.estimated_pnl) >= 0 ? 'num-up' : 'num-down'">
                      {{ formatMoney(s.row.estimated_pnl, 0, true) }}
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="粗估总资产" min-width="120" align="right" header-align="right">
                  <template #default="s">
                    <span class="num-cell">{{ formatMoney(s.row.estimated_total_assets) }}</span>
                  </template>
                </el-table-column>
              </el-table>
              <template #card="{ row }">
                <div class="m-card">
                  <div class="m-card-row">
                    <div class="m-card-title">{{ row.label }}</div>
                    <div class="m-card-val-main">{{ formatMoney(row.estimated_total_assets) }}</div>
                  </div>
                  <div class="m-card-metrics" style="margin-top: 6px;">
                    <div class="m-card-metric">
                      <span class="m-card-metric-label">粗估盈亏</span>
                      <span class="m-card-metric-val" :class="Number(row.estimated_pnl) >= 0 ? 'num-up' : 'num-down'">
                        {{ formatMoney(row.estimated_pnl, 0, true) }}
                      </span>
                    </div>
                  </div>
                </div>
              </template>
              </DataTable>
            </el-card>

            <el-card shadow="never" class="merge-card" header="资产大类汇总">
              <DataTable :rows="macroAllocationAnalysis" row-key="group" label="资产大类汇总">
              <el-table :data="macroAllocationAnalysis" stripe size="small" class="allocation-table" style="width: 100%" aria-label="资产大类汇总">
                <el-table-column prop="group" label="大类" width="80" align="center" header-align="center" />
                <el-table-column label="金额" min-width="110" align="right" header-align="right">
                  <template #default="scope"><span class="num-cell">{{ formatMoney(scope.row.amount) }}</span></template>
                </el-table-column>
                <el-table-column label="占比" width="88" align="center" header-align="center">
                  <template #default="scope">{{ Number(scope.row.percentage || 0).toFixed(1) }}%</template>
                </el-table-column>
                <el-table-column label="持仓浮盈" min-width="100" align="right" header-align="right">
                  <template #default="scope">
                    <span class="num-cell" :class="(scope.row.profit >= 0) ? 'num-up' : 'num-down'">
                      {{ formatMoney(scope.row.profit, 2, true) }}
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="预计年化" width="88" align="center" header-align="center">
                  <template #default="scope">
                    <span class="num-info" style="font-weight:700;">{{ scope.row.expected_return?.toFixed(2) }}%</span>
                  </template>
                </el-table-column>
              </el-table>
              <template #card="{ row }">
                <div class="m-card">
                  <div class="m-card-row">
                    <div class="m-card-title">
                      <span>{{ row.group }}</span>
                      <el-tag size="small" style="margin-left: 6px;">{{ Number(row.percentage || 0).toFixed(1) }}%</el-tag>
                    </div>
                    <div class="m-card-val-main">{{ formatMoney(row.amount) }}</div>
                  </div>
                  <div class="m-card-metrics" style="margin-top: 6px;">
                    <div class="m-card-metric">
                      <span class="m-card-metric-label">持仓浮盈</span>
                      <span class="m-card-metric-val" :class="(row.profit >= 0) ? 'num-up' : 'num-down'">
                        {{ formatMoney(row.profit, 2, true) }}
                      </span>
                    </div>
                    <div class="m-card-metric">
                      <span class="m-card-metric-label">预计年化</span>
                      <span class="m-card-metric-val" style="font-weight: 700;">{{ row.expected_return?.toFixed(2) }}%</span>
                    </div>
                  </div>
                </div>
              </template>
              </DataTable>
            </el-card>
          </section>
        </div><!-- /merge-grid -->
      </el-tab-pane>

      <el-tab-pane name="target" label="设目标">
        <div class="merge-grid">

          <!-- 右：目标与纪律 -->
          <section class="merge-pane">
            <div class="merge-pane-title">目标与纪律</div>

            <el-card shadow="never" class="merge-card target-panel" v-loading="disciplinePresetLoading">
              <div class="preset-row">
                <div class="preset-row-label">目标尺子</div>
                <div class="preset-seg" role="group" aria-label="目标尺子">
                  <button
                    v-for="p in (disciplinePresets || [])"
                    :key="p.id"
                    type="button"
                    class="preset-seg-btn"
                    :class="{ active: p.id === disciplinePresetActiveId || p.active }"
                    :disabled="presetApplying || disciplinePresetLoading || p.id === disciplinePresetActiveId || p.active"
                    :title="presetTitle(p)"
                    @click="onApplyPreset(p.id)"
                  >{{ p.label }}</button>
                </div>
              </div>
              <div class="preset-meta">
                <span class="preset-meta-main">当前 · {{ activePresetLabel }}</span>
                <span class="preset-meta-sub">{{ activePresetHint }}</span>
              </div>
              <div class="hint preset-guard">只改目标与安全带；优先加仓 / 禁开 / 个股上限不动</div>

              <div class="gap-list" style="margin-top: 12px;">
                <div v-for="row in gapRows" :key="row.key">
                  <div class="gap-row-head">
                    <span class="gap-label">{{ row.label }}</span>
                    <span class="gap-nums">
                      <b class="gap-actual">{{ fmtPct(row.actual) }}</b>
                      <span class="gap-arrow">→</span>
                      目标 {{ fmtPct(row.target) }}
                      <template v-if="row.gapAmt">
                        · {{ formatMoney(Math.abs(row.gapAmt), 0) }}{{ row.gapAmt > 0 ? '偏少' : '偏多' }}
                      </template>
                    </span>
                  </div>
                  <el-progress
                    :percentage="Math.min(Math.max(Number(row.actual || 0), 0), 100)"
                    :stroke-width="8"
                    :color="row.barColor"
                  />
                </div>
                <div class="hint">带宽 ±{{ fmtPct(bandPct) }}；超出才出再平衡建议</div>
              </div>
            </el-card>

            <!-- 卫星仓进度：510880 ~6% + 159201 ~4% -->
            <el-card shadow="never" class="merge-card" v-if="satelliteRows.length">
              <template #header>
                <div>
                  <div class="section-title">卫星仓（红利 + 自由现金流）</div>
                  <div class="hint">510880 ~6% + 159201 ~4%，合计约 10%；从格力/石化/REIT 转</div>
                </div>
              </template>
              <div class="satellite-overall">
                整体进度
                <b :class="satOverall >= 99 ? 'num-up' : ''">{{ satOverall.toFixed(1) }}%</b>
                <span class="hint">（已配置 {{ fmtPct(satAchieved) }} / 目标 {{ fmtPct(satTarget) }}）</span>
              </div>
              <div class="satellite-list">
                <div v-for="r in satelliteRows" :key="r.code" class="satellite-item">
                  <div class="satellite-head">
                    <span class="satellite-name">{{ r.label }}</span>
                    <span class="satellite-nums">
                      <b>{{ fmtPct(r.pct) }}</b> / {{ fmtPct(r.target_pct) }}
                      <template v-if="r.need_amount > 0">
                        · 还差 {{ formatMoney(r.need_amount) }}
                        <template v-if="r.last_price > 0">（约 {{ r.need_lots }} 手）</template>
                      </template>
                      <template v-else-if="r.pct >= r.target_pct">· 已到位</template>
                    </span>
                  </div>
                  <el-progress
                    :percentage="Math.min(Math.max(Number(r.pct) / Number(r.target_pct) * 100, 0), 100)"
                    :stroke-width="8"
                    :status="r.pct >= r.target_pct ? 'success' : undefined"
                  />
                  <div v-if="!r.held && r.pct === 0" class="hint">未建仓（0 份）——真买后从交易页录入即自动纳入进度</div>
                </div>
              </div>
            </el-card>
        </section>
        </div><!-- /merge-grid -->
      </el-tab-pane>

      <el-tab-pane name="deviation" label="处理偏离">
        <div class="merge-grid">
          <section class="merge-pane">

            <el-card shadow="never" class="merge-card" v-loading="disciplineLoading">
              <template #header><span class="section-title">纪律检查</span></template>
              <div class="breach-list">
                <div v-for="(b, i) in visibleBreaches" :key="i" class="breach-item" :class="'lv-' + (b.level || 'info')">
                  <div class="breach-head">
                    <span>{{ b.title }}</span>
                    <el-tag size="small" :type="tagType(b.level)">{{ levelLabel(b.level) }}</el-tag>
                  </div>
                  <div class="breach-text">{{ b.text }}</div>
                </div>
                <el-empty v-if="!visibleBreaches.length" description="暂无非正常提醒" :image-size="56" />
              </div>
            </el-card>

            <el-card shadow="never" class="merge-card" header="问题清单" v-if="storyIssues.length">
              <div class="issue-list">
                <div v-for="(iss, i) in storyIssues" :key="iss.id + '-' + i" class="issue-item" :class="'lv-' + (iss.level || 'info')">
                  <div class="issue-head">
                    <span>{{ iss.title }}</span>
                    <el-tag size="small" :type="tagType(iss.level)">{{ levelLabel(iss.level) }}</el-tag>
                  </div>
                  <div class="issue-text">{{ iss.text }}</div>
                  <div v-if="iss.action_hint" class="hint">{{ iss.action_hint }}</div>
                </div>
              </div>
            </el-card>

            <el-card shadow="never" class="merge-card" v-if="planItems.length">
              <template #header>
                <div>
                  <div class="section-title">个人计划</div>
                  <div class="hint">分批建仓 / 标的软上限等，只提醒不自动下单</div>
                </div>
              </template>
              <div class="breach-list">
                <div v-for="(p, i) in planItems" :key="i" class="breach-item" :class="'lv-' + (p.level || 'info')">
                  <div class="breach-head">
                    <span>{{ p.title }}</span>
                    <el-tag size="small" :type="tagType(p.level)">{{ levelLabel(p.level) }}</el-tag>
                  </div>
                  <div class="breach-text">{{ p.text }}</div>
                  <div v-if="p.target_amount" class="plan-progress" style="margin-top:8px;">
                    <el-progress
                      :percentage="Math.min(Number(p.progress_pct || 0), 100)"
                      :stroke-width="10"
                      :status="Number(p.remaining_amount || 0) <= 0 ? 'success' : undefined"
                    />
                    <div class="hint" style="margin-top:4px;" v-if="p.suggested_next_amount">
                      建议下次约 {{ formatMoney(p.suggested_next_amount) }}
                    </div>
                  </div>
                </div>
              </div>
            </el-card>

            <el-card shadow="never" class="merge-card">
              <template #header>
                <div>
                  <div class="section-title">再平衡建议</div>
                  <div class="hint">只读建议；可生成草稿，确认后才入账</div>
                </div>
              </template>
              <DataTable :rows="actions" :loading="disciplineLoading" row-key="code" empty-text="暂无建议" label="再平衡建议">
              <el-table :data="actions" stripe size="small" empty-text="暂无建议" aria-label="再平衡建议">
                <el-table-column label="方向" width="72">
                  <template #default="s">{{ s.row.side === 'sell' ? '卖出' : '买入' }}</template>
                </el-table-column>
                <el-table-column prop="name" label="名称" min-width="100" show-overflow-tooltip />
                <el-table-column prop="code" label="代码" width="88" />
                <el-table-column label="金额" width="100" align="right" header-align="right">
                  <template #default="s"><span class="num-cell">{{ formatMoney(s.row.amount) }}</span></template>
                </el-table-column>
                <el-table-column prop="reason" label="原因" min-width="140" show-overflow-tooltip />
              </el-table>
              <template #card="{ row }">
                <div class="m-card">
                  <div class="m-card-row">
                    <div class="m-card-title">
                      <el-tag :type="row.side === 'sell' ? 'danger' : 'success'" size="small">
                        {{ row.side === 'sell' ? '卖出' : '买入' }}
                      </el-tag>
                      <span style="margin-left: 6px;">{{ row.name }}</span>
                      <span class="m-card-sub" style="margin-left: 6px;">{{ row.code }}</span>
                    </div>
                    <div class="m-card-val-main">{{ formatMoney(row.amount) }}</div>
                  </div>
                  <div v-if="row.reason" class="m-card-sub" style="margin-top: 4px;">{{ row.reason }}</div>
                </div>
              </template>
              </DataTable>
            </el-card>
          </section>
        </div>

        <!-- ③ 段尾：查证用的两块默认收起（上面三块才是"要动手的"） -->
        <el-collapse v-model="deviationTailOpen" class="deviation-collapse">
          <el-collapse-item name="category-detail">
            <template #title>
              <span class="section-title">细分类别明细（点开看）</span>
            </template>
        <el-card shadow="never" class="merge-card" header="细分类别明细">
          <DataTable :rows="allocationAnalysis" row-key="category" label="细分类别明细">
          <el-table :data="allocationAnalysis" stripe size="small" class="allocation-table" style="width: 100%" aria-label="细分类别明细">
            <el-table-column prop="category" label="资产类别" width="110" align="center" header-align="center" fixed="left" />
            <el-table-column label="市值/金额" min-width="120" align="right" header-align="right">
              <template #default="scope"><span class="num-cell">{{ formatMoney(scope.row.market_value) }}</span></template>
            </el-table-column>
            <el-table-column label="总资产占比" width="100" align="center" header-align="center">
              <template #default="scope">{{ scope.row.percentage?.toFixed(1) }}%</template>
            </el-table-column>
            <el-table-column label="持仓浮盈" min-width="110" align="right" header-align="right">
              <template #default="scope">
                <span class="num-cell" :class="(scope.row.profit >= 0 ) ? 'num-up' : 'num-down'">
                  {{ formatMoney(scope.row.profit, 2, true) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="全周期盈亏" min-width="110" align="right" header-align="right">
              <template #default="scope">
                <span class="num-cell" :class="((scope.row.lifetime_profit || 0) >= 0 ) ? 'num-up' : 'num-down'">
                  {{ formatMoney(scope.row.lifetime_profit || 0, 2, true) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="浮盈率" width="90" align="center" header-align="center">
              <template #default="scope">
                <span :class="(scope.row.profit_rate >= 0 ) ? 'num-up' : 'num-down'">
                  {{ formatPercent(scope.row.profit_rate, 2) }}
                </span>
              </template>
            </el-table-column>
            <el-table-column prop="count" label="标的数" width="72" align="center" header-align="center" />
            <el-table-column label="预计年化" width="90" align="center" header-align="center">
              <template #default="scope">
                <span class="num-info" style="font-weight:700;">{{ scope.row.expected_annual_return?.toFixed(1) }}%</span>
              </template>
            </el-table-column>
          </el-table>
          <template #card="{ row }">
            <div class="m-card">
              <div class="m-card-row">
                <div class="m-card-title">
                  <span>{{ row.category }}</span>
                  <el-tag size="small" style="margin-left: 6px;">{{ row.percentage?.toFixed(1) }}%</el-tag>
                </div>
                <div class="m-card-val-main">{{ formatMoney(row.market_value) }}</div>
              </div>
              <div class="m-card-metrics" style="margin-top: 6px;">
                <div class="m-card-metric">
                  <span class="m-card-metric-label">持仓浮盈</span>
                  <span class="m-card-metric-val" :class="(row.profit >= 0 ) ? 'num-up' : 'num-down'">
                    {{ formatMoney(row.profit, 2, true) }} ({{ formatPercent(row.profit_rate, 2) }})
                  </span>
                </div>
                <div class="m-card-metric">
                  <span class="m-card-metric-label">全周期盈亏</span>
                  <span class="m-card-metric-val" :class="((row.lifetime_profit || 0) >= 0 ) ? 'num-up' : 'num-down'">
                    {{ formatMoney(row.lifetime_profit || 0, 2, true) }}
                  </span>
                </div>
              </div>
              <div class="m-card-meta" style="margin-top: 4px;">
                <span>标的数：{{ row.count }}</span>
                <span v-if="row.expected_annual_return != null">预计年化：{{ row.expected_annual_return?.toFixed(1) }}%</span>
              </div>
            </div>
          </template>
          </DataTable>
        </el-card>

          </el-collapse-item>
          <el-collapse-item name="discipline-drafts">
            <template #title>
              <span class="section-title">纪律草稿（点开看）</span>
            </template>

        <el-card shadow="never" class="merge-card">
          <template #header>
            <div class="card-head">
              <div>
                <div class="section-title">纪律草稿</div>
                <div class="hint">可编辑后再确认；买入金额单默认「申购待确认」</div>
              </div>
              <div class="card-actions">
                <el-button size="small" :loading="disciplineDraftLoading" @click="fetchDisciplineDrafts">刷新草稿</el-button>
                <el-button size="small" type="warning" :loading="confirmingDrafts" @click="onConfirmSelectedDrafts">批量确认</el-button>
              </div>
            </div>
          </template>
          <DataTable :rows="disciplineDrafts" :loading="disciplineDraftLoading" row-key="id" empty-text="暂无草稿" label="纪律草稿">
          <el-table
            aria-label="纪律草稿"
            :data="disciplineDrafts"
            stripe
            size="small"
            empty-text="暂无草稿"
            @selection-change="onDraftSelectionChange"
          >
            <el-table-column type="selection" width="44" fixed="left" />
            <el-table-column label="方向" width="72">
              <template #default="s">{{ s.row.side === 'sell' ? '卖出' : '买入' }}</template>
            </el-table-column>
            <el-table-column prop="name" label="名称" min-width="100" fixed="left" />
            <el-table-column prop="code" label="代码" width="90" />
            <el-table-column label="金额" width="100" align="right" header-align="right">
              <template #default="s"><span class="num-cell">{{ formatMoney(s.row.amount) }}</span></template>
            </el-table-column>
            <el-table-column label="数量" width="88" align="right" header-align="right">
              <template #default="s">{{ s.row.quantity ? Number(s.row.quantity).toFixed(2) : '—' }}</template>
            </el-table-column>
            <el-table-column prop="reason" label="原因" min-width="140" show-overflow-tooltip />
            <el-table-column prop="created_at" label="创建" width="140" />
            <el-table-column label="操作" width="200" align="center">
              <template #default="s">
                <el-button type="primary" link @click="openDraftEdit(s.row)">编辑</el-button>
                <el-button type="primary" link :loading="draftBusy === 'confirm:' + s.row.id" :disabled="!!draftBusy" @click="onConfirmDraft(s.row)">确认入账</el-button>
                <el-button type="danger" link :loading="draftBusy === 'delete:' + s.row.id" :disabled="!!draftBusy" @click="onDeleteDraft(s.row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
          </DataTable>
        </el-card>

          </el-collapse-item>
        </el-collapse>
      </el-tab-pane>
    </el-tabs>

<el-dialog v-model="disciplinePolicyDialog" title="纪律 / 目标参数" width="560px" destroy-on-close>
      <el-alert
        title="改参数只影响提醒和建议，不会自动买卖。权益/固收/存款三项目标合计应约 100%。"
        type="info"
        :closable="false"
        show-icon
        style="margin-bottom: 12px;"
      />
      <el-form label-width="130px" v-if="disciplinePolicy">
        <el-form-item label="权益下限%">
          <el-input-number v-model="disciplinePolicy.equity_min_pct" :min="0" :max="100" :step="1" />
        </el-form-item>
        <el-form-item label="权益上限%">
          <el-input-number v-model="disciplinePolicy.equity_max_pct" :min="0" :max="100" :step="1" />
        </el-form-item>
        <el-form-item label="防守下限%">
          <el-input-number v-model="disciplinePolicy.defensive_min_pct" :min="0" :max="100" :step="1" />
        </el-form-item>
        <el-form-item label="单票上限%">
          <el-input-number v-model="disciplinePolicy.single_holding_max_pct" :min="1" :max="100" :step="1" />
        </el-form-item>
        <el-form-item label="目标权益%">
          <el-input-number v-model="disciplinePolicy.targets.equity_pct" :min="0" :max="100" :step="1" />
        </el-form-item>
        <el-form-item label="目标固收%">
          <el-input-number v-model="disciplinePolicy.targets.fixed_income_pct" :min="0" :max="100" :step="1" />
        </el-form-item>
        <el-form-item label="目标存款%">
          <el-input-number v-model="disciplinePolicy.targets.deposit_pct" :min="0" :max="100" :step="1" />
        </el-form-item>
        <el-form-item label="再平衡带宽%">
          <el-input-number v-model="disciplinePolicy.rebalance_band_pct" :min="0" :max="20" :step="0.5" />
        </el-form-item>
        <el-form-item label="优先加仓代码">
          <el-input v-model="disciplinePolicy.preferred_buy_code" placeholder="如 159352 或留空" />
        </el-form-item>
        <el-form-item label="优先加仓名称">
          <el-input v-model="disciplinePolicy.preferred_buy_name" placeholder="如 中证A500ETF" />
        </el-form-item>
        <el-form-item label="分批买入目标金额">
          <el-input-number
            v-model="batchTargetAmount"
            :min="0"
            :step="10000"
            :controls="true"
          />
        </el-form-item>
        <el-form-item label="个股上限 (示例 000651)%">
          <el-input-number v-model="greeLimitPct" :min="1" :max="100" :step="1" />
        </el-form-item>
        <el-form-item label="格力软上限%">
          <el-input-number v-model="disciplinePolicy.plans.gree_soft_max_pct" :min="0" :max="100" :step="1" />
        </el-form-item>
        <el-form-item label="高股息桶权益上限%">
          <el-input-number v-model="disciplinePolicy.focus.dividend_bucket_equity_max_pct" :min="0" :max="100" :step="1" />
        </el-form-item>
        <el-form-item label="黄金目标区间%">
          <div class="range-inputs">
            <el-input-number v-model="disciplinePolicy.focus.gold_target_min_pct" :min="0" :max="100" :step="0.5" />
            <span class="range-sep">—</span>
            <el-input-number v-model="disciplinePolicy.focus.gold_target_max_pct" :min="0" :max="100" :step="0.5" />
          </div>
        </el-form-item>
        <el-form-item label="格力减仓目标%">
          <el-input-number v-model="greeReducePct" :min="0" :max="100" :step="0.5" />
        </el-form-item>
        <el-form-item label="防守额外品类">
          <el-select
            v-model="disciplinePolicy.defensive_extra_categories"
            multiple
            filterable
            allow-create
            default-first-option
            placeholder="如 黄金 / REITs（可选）"
            style="width: 100%"
          >
            <el-option label="黄金" value="黄金" />
            <el-option label="REITs" value="REITs" />
            <el-option label="港股ETF" value="港股ETF" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="cancelPolicy">取消</el-button>
        <el-button type="primary" :loading="policySaving" @click="onSavePolicy">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="disciplineDraftEditDialog" title="编辑纪律草稿" width="440px" destroy-on-close>
      <el-form label-width="90px" v-if="disciplineDraftEditForm">
        <el-form-item label="标的">
          <span>{{ disciplineDraftEditForm.name }}（{{ disciplineDraftEditForm.code }}）</span>
        </el-form-item>
        <el-form-item label="方向">
          <span>{{ disciplineDraftEditForm.side === 'sell' ? '卖出' : '买入' }}</span>
        </el-form-item>
        <el-form-item label="数量">
          <el-input-number v-model="disciplineDraftEditForm.quantity" :min="0" :step="1" :precision="4" style="width:100%" />
        </el-form-item>
        <el-form-item label="价格">
          <el-input-number v-model="disciplineDraftEditForm.price" :min="0" :step="0.01" :precision="4" style="width:100%" />
        </el-form-item>
        <el-form-item label="金额">
          <el-input-number v-model="disciplineDraftEditForm.amount" :min="0.01" :step="100" :precision="2" style="width:100%" />
        </el-form-item>
        <el-form-item label="账户">
          <el-input v-model="disciplineDraftEditForm.account" />
        </el-form-item>
        <el-form-item label="原因">
          <el-input v-model="disciplineDraftEditForm.reason" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="disciplineDraftEditDialog = false">取消</el-button>
        <el-button type="primary" :loading="draftEditSaving" @click="onSaveDraftEdit">保存</el-button>
      </template>
    </el-dialog>
  </PageShell>
</template>

<script setup>
import PageShell from '../components/PageShell.vue';
import DataTable from '../components/DataTable.vue';
import { formatPercent } from '../utils/index.js';
import { computed, onMounted, watch, nextTick, ref } from 'vue';
import { useAppCtx } from '../composables/useAppCtx.js';

const {
  dashboard,
  allocationAnalysis,
  macroAllocationAnalysis,
  allocationSummary,
  allocationHealth,
  portfolioExpectedReturn,
  allocationStory,
  allocationStoryLoading,
  fetchAllocationStory,
  formatMoney,
  disciplineDrafts,
  disciplinePolicy,
  disciplineLoading,
  disciplineDraftLoading,
  disciplinePolicyDialog,
  disciplineDraftEditDialog,
  disciplineDraftEditForm,
  refreshDiscipline,
  openPolicyDialog,
  cancelPolicy,
  savePolicy,
  greeReducePct,
  createDraftsFromReport,
  openDraftEdit,
  saveDraftEdit,
  deleteDraft,
  confirmDraft,
  confirmSelectedDrafts,
  onDraftSelectionChange,
  fetchDisciplineDrafts,
  disciplinePresets,
  disciplinePresetActiveId,
  disciplinePresetLoading,
  applyDisciplinePreset,
  breaches,
  actions,
  planItems,
  snapshot,
  targets,
  summaryText,
  resolvedTheme,
} = useAppCtx();

// === 页面分三段（看现状 / 设目标 / 处理偏离）===
// 按「看 → 设 → 调」分三段；深链用 ?seg=target 落到某段（不引入 vue-router）。
const SEG_KEYS = ['overview', 'target', 'deviation'];

function initialSeg() {
  try {
    const q = new URLSearchParams(window.location.search).get('seg');
    return SEG_KEYS.includes(String(q)) ? String(q) : 'overview';
  } catch {
    return 'overview';
  }
}

const seg = ref(initialSeg());

watch(seg, (value) => {
  try {
    const url = new URL(window.location.href);
    url.searchParams.set('seg', value);
    // replaceState 而不是 pushState：切段是同一页内的视图切换，不该污染浏览历史
    window.history.replaceState(window.history.state, '', url);
  } catch {
    /* 深链只是便利功能，失败不影响使用 */
  }
});

// ③「处理偏离」段尾的两块（细分类别明细 / 纪律草稿）默认收起：先把"要动手的"三块放在最上面，
// 需要查证细节时再点开。空数组 = 全部收起（el-collapse 的 v-model 就是展开项的 name 列表）。
const deviationTailOpen = ref([]);
// 草稿的 确认入账/删除 都是写操作（模块里没有 in-flight 标志），这里包一层防连点：
// 进行中同一行按钮转圈，其余行按钮禁用。
const draftBusy = ref('');

async function runDraftWrite(key, fn) {
  if (draftBusy.value) return;
  draftBusy.value = key;
  try {
    await fn();
  } finally {
    if (draftBusy.value === key) draftBusy.value = '';
  }
}

const onConfirmDraft = (row) => runDraftWrite(`confirm:${row?.id}`, () => confirmDraft(row));
const onDeleteDraft = (row) => runDraftWrite(`delete:${row?.id}`, () => deleteDraft(row));

// 其余写操作按钮的防连点（模块里没有可视的 in-flight 标志，统一在本页包一层）
const draftsGenerating = ref(false);
const confirmingDrafts = ref(false);
const policySaving = ref(false);
const draftEditSaving = ref(false);
const presetApplying = ref(false);

/** 通用写操作闸门：进入前判断，finally 复位 */
async function withBusy(flag, fn) {
  if (flag.value) return undefined;
  flag.value = true;
  try {
    return await fn();
  } finally {
    flag.value = false;
  }
}

const onGenerateDrafts = () => withBusy(draftsGenerating, () => createDraftsFromReport());
const onConfirmSelectedDrafts = () => withBusy(confirmingDrafts, () => confirmSelectedDrafts());
const onSavePolicy = () => withBusy(policySaving, () => savePolicy());
const onSaveDraftEdit = () => withBusy(draftEditSaving, () => saveDraftEdit());
const onApplyPreset = (id) => withBusy(presetApplying, () => applyDisciplinePreset(id));

if (disciplinePolicy.value && !disciplinePolicy.value.targets) {
  disciplinePolicy.value.targets = { equity_pct: 45, fixed_income_pct: 30, deposit_pct: 25 };
}
if (disciplinePolicy.value && !disciplinePolicy.value.plans) {
  disciplinePolicy.value.plans = {};
}
if (disciplinePolicy.value && !Array.isArray(disciplinePolicy.value.defensive_extra_categories)) {
  disciplinePolicy.value.defensive_extra_categories = [];
}
if (disciplinePolicy.value && !Array.isArray(disciplinePolicy.value.named_limits)) {
  disciplinePolicy.value.named_limits = [];
}

const batchTargetAmount = computed({
  get() {
    const p = disciplinePolicy.value?.plans;
    return p?.batch_buy_target_amount ?? p?.a500_batch_target_amount ?? 0;
  },
  set(v) {
    if (!disciplinePolicy.value) return;
    if (!disciplinePolicy.value.plans) disciplinePolicy.value.plans = {};
    const n = Number(v || 0);
    disciplinePolicy.value.plans.batch_buy_target_amount = n;
    disciplinePolicy.value.plans.a500_batch_target_amount = n;
  },
});

const greeLimitPct = computed({
  get() {
    const limits = disciplinePolicy.value?.named_limits || [];
    const g = limits.find((x) => String(x.code) === '000651');
    return g?.max_pct ?? 15;
  },
  set(v) {
    const n = Number(v);
    if (!disciplinePolicy.value) return;
    const limits = Array.isArray(disciplinePolicy.value.named_limits)
      ? [...disciplinePolicy.value.named_limits]
      : [];
    const idx = limits.findIndex((x) => String(x.code) === '000651');
    if (idx >= 0) limits[idx] = { ...limits[idx], max_pct: n };
    else limits.push({ code: '000651', name: '格力电器', max_pct: n });
    disciplinePolicy.value.named_limits = limits;
    if (!disciplinePolicy.value.plans) disciplinePolicy.value.plans = {};
    disciplinePolicy.value.plans.gree_soft_max_pct = n;
  },
});

const story = computed(() => allocationStory?.value ?? allocationStory ?? null);

const storyHeadline = computed(() => {
  const h = story.value?.headline;
  if (h) return h;
  return allocationSummary?.value?.comment || summaryText?.value || '加载结构与纪律…';
});

const storyBullets = computed(() => {
  const b = story.value?.bullets;
  return Array.isArray(b) ? b : [];
});

// 卫星仓（510880 ~6% + 159201 ~4%）进度
const satellite = computed(() => story.value?.satellite || null);
const satelliteRows = computed(() => (Array.isArray(satellite.value?.rows) ? satellite.value.rows : []));
const satOverall = computed(() => Number(satellite.value?.overall_progress_pct || 0));
const satAchieved = computed(() => Number(satellite.value?.achieved_total_pct || 0));
const satTarget = computed(() => Number(satellite.value?.target_total_pct || 0));

const storyIssues = computed(() => {
  const list = story.value?.issues;
  return Array.isArray(list) ? list : [];
});

const issueWarnCount = computed(() => storyIssues.value.filter((x) => x.level === 'warning').length);

const severityLabel = computed(() => {
  const s = story.value?.severity || 'ok';
  if (s === 'warning') return '需关注';
  if (s === 'info') return '有提示';
  return '大致合适';
});

const severityTagType = computed(() => {
  const s = story.value?.severity || 'ok';
  if (s === 'warning') return 'warning';
  if (s === 'info') return 'info';
  return 'success';
});

const equityTone = computed(() => {
  const list = allocationHealth?.value ?? allocationHealth ?? [];
  const arr = Array.isArray(list) ? list : [];
  const item = arr.find((x) => x.code === 'equity_band' || x.label === '权益波动暴露');
  if (item?.level === 'warning' || item?.status === '偏高') return 'warn';
  if (item?.status === '偏低') return 'info';
  return '';
});

const displayEquityPct = computed(() => {
  const s = story.value?.snapshot;
  if (s && s.equity_pct != null) return Number(s.equity_pct);
  return Number(allocationSummary?.value?.equityRatio || 0);
});
const displayEquityAmount = computed(() => {
  const s = story.value?.snapshot;
  if (s && s.equity_mv != null) return Number(s.equity_mv);
  return Number(allocationSummary?.value?.equityAmount || 0);
});
const displayDefensivePct = computed(() => {
  const s = story.value?.snapshot;
  if (s && s.defensive_pct != null) return Number(s.defensive_pct);
  return Number(allocationSummary?.value?.defensiveRatio || 0);
});
const displayDefensiveAmount = computed(() => {
  const s = story.value?.snapshot;
  if (s) return Number(s.fixed_mv || 0) + Number(s.deposit_mv || 0);
  return Number(allocationSummary?.value?.defensiveAmount || 0);
});

const bandPct = computed(() => Number(targets?.value?.band_pct ?? story.value?.policy?.rebalance_band_pct ?? 3));

const gapRows = computed(() => {
  const snap = snapshot?.value ?? snapshot ?? {};
  const t = targets?.value ?? targets ?? {};
  const gaps = story.value?.gaps || {};
  const rows = [
    { key: 'equity', label: '权益', actual: snap.equity_pct, target: t.equity_pct, gapAmt: gaps.equity_amount || 0 },
    { key: 'fi', label: '固收', actual: snap.fixed_income_pct, target: t.fixed_income_pct, gapAmt: gaps.fixed_income_amount || 0 },
    { key: 'dep', label: '存款', actual: snap.deposit_pct, target: t.deposit_pct, gapAmt: gaps.deposit_amount || 0 },
  ];
  return rows.map((r) => {
    const actual = Number(r.actual || 0);
    const target = Number(r.target || 0);
    const diff = Math.abs(actual - target);
    let barColor = 'var(--app-primary)';
    if (diff > bandPct.value) barColor = 'var(--app-warn)';
    return { ...r, actual, target, barColor };
  });
});

const visibleBreaches = computed(() => {
  const list = breaches?.value ?? breaches ?? [];
  if (!Array.isArray(list)) return [];
  return list.filter((b) => b.level !== 'ok');
});

const storyScenarios = computed(() => story.value?.scenarios || []);

const activePresetLabel = computed(() => {
  const id = disciplinePresetActiveId?.value ?? disciplinePresetActiveId;
  const list = disciplinePresets?.value ?? disciplinePresets ?? [];
  const arr = Array.isArray(list) ? list : [];
  const hit = arr.find((p) => p.id === id || p.active);
  if (hit) return hit.label;
  return id ? String(id) : '自定义';
});

const activePresetHint = computed(() => {
  const list = disciplinePresets?.value ?? disciplinePresets ?? [];
  const arr = Array.isArray(list) ? list : [];
  const id = disciplinePresetActiveId?.value ?? disciplinePresetActiveId;
  const hit = arr.find((p) => p.id === id || p.active);
  if (hit) {
    const t = hit.targets || {};
    return `权益 ${Number(t.equity_pct || 0).toFixed(0)} · 固收 ${Number(t.fixed_income_pct || 0).toFixed(0)} · 存款 ${Number(t.deposit_pct || 0).toFixed(0)}`;
  }
  const t = targets?.value ?? targets ?? {};
  if (t.equity_pct != null) {
    return `权益 ${Number(t.equity_pct || 0).toFixed(0)} · 固收 ${Number(t.fixed_income_pct || 0).toFixed(0)} · 存款 ${Number(t.deposit_pct || 0).toFixed(0)}（手调）`;
  }
  return '手调参数，未匹配三套预设';
});

const presetTitle = (p) => {
  if (!p) return '';
  const t = p.targets || {};
  const ratio = `权益 ${Number(t.equity_pct || 0).toFixed(0)}% / 固收 ${Number(t.fixed_income_pct || 0).toFixed(0)}% / 存款 ${Number(t.deposit_pct || 0).toFixed(0)}%`;
  return [p.summary, ratio, p.detail].filter(Boolean).join(' · ');
};

const refreshAll = async () => {
  const tasks = [];
  if (typeof refreshDiscipline === 'function') tasks.push(refreshDiscipline());
  if (typeof fetchAllocationStory === 'function') tasks.push(fetchAllocationStory());
  if (typeof fetchDisciplineDrafts === 'function') tasks.push(fetchDisciplineDrafts());
  await Promise.all(tasks);
};

const fmtPct = (v) => {
  if (v === null || v === undefined || v === '') return '—';
  const n = Number(v);
  if (Number.isNaN(n)) return '—';
  return `${n.toFixed(1)}%`;
};

const tagType = (lv) => {
  if (lv === 'warning') return 'warning';
  if (lv === 'ok') return 'success';
  return 'info';
};

const levelLabel = (lv) => {
  if (lv === 'warning') return '提醒';
  if (lv === 'ok') return '正常';
  return '说明';
};

const paintCharts = async () => {
  const { renderAllocationChartsView, waitForChartDom } = await import('../charts/index.js');
  const ready = await waitForChartDom(['allocationChart', 'categoryChart']);
  if (!ready) return;
  await nextTick();
  renderAllocationChartsView(macroAllocationAnalysis.value, allocationAnalysis.value);
};

onMounted(() => {
  paintCharts();
  refreshAll();
});

watch(
  [macroAllocationAnalysis, allocationAnalysis],
  () => {
    paintCharts();
  },
  { deep: true },
);

watch(
  () => resolvedTheme?.value ?? resolvedTheme,
  () => {
    paintCharts();
  },
);
</script>

<style scoped>
/* 分段 tab 内只有一个 pane，用单列 */
.merge-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 14px;
  margin-bottom: 14px;
  align-items: start;
}
.merge-pane {
  min-width: 0;
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: var(--app-surface);
  padding: 14px;
  color: var(--app-text);
}
.merge-pane-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--app-muted);
  margin-bottom: 10px;
}
.merge-card { margin-bottom: 12px; }
.section-title { font-size: 15px; font-weight: 700; color: var(--app-text); }
.hint { font-size: 12px; color: var(--app-soft); margin-top: 2px; }
.card-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
}
.card-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.story-hero {
  margin-bottom: 14px;
  border: 1px solid var(--app-border);
  background:
    linear-gradient(135deg, color-mix(in srgb, var(--app-primary) 12%, transparent), transparent 55%),
    var(--app-surface);
}
.story-hero-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 8px;
}
.story-kicker {
  font-size: 12px;
  font-weight: 600;
  color: var(--app-muted);
  margin-bottom: 4px;
}
.story-headline {
  font-size: 18px;
  font-weight: 750;
  line-height: 1.45;
  color: var(--app-text);
}
.story-bullets {
  margin: 0;
  padding-left: 18px;
  color: var(--app-muted);
  font-size: 13px;
  line-height: 1.6;
}
.target-panel {
  border: 1px solid var(--app-border);
}
.preset-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.preset-row-label {
  font-size: 13px;
  font-weight: 700;
  color: var(--app-text);
  flex: 0 0 auto;
}
.preset-seg {
  display: inline-flex;
  padding: 3px;
  border-radius: 10px;
  background: color-mix(in srgb, var(--app-bg0) 70%, var(--app-surface));
  border: 1px solid var(--app-border);
  gap: 2px;
  flex: 1 1 auto;
  min-width: 0;
  max-width: 100%;
}
.preset-seg-btn {
  flex: 1 1 0;
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--app-muted);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.2;
  padding: 7px 10px;
  border-radius: 8px;
  cursor: pointer;
  transition: background .15s ease, color .15s ease;
}
.preset-seg-btn:hover:not(:disabled) {
  color: var(--app-text);
  background: color-mix(in srgb, var(--app-surface) 80%, transparent);
}
.preset-seg-btn.active {
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--app-primary) 35%, var(--app-border));
  font-weight: 750;
}
.preset-seg-btn:disabled:not(.active) {
  opacity: .55;
  cursor: not-allowed;
}
.preset-seg-btn.active:disabled {
  cursor: default;
  opacity: 1;
}
.preset-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px 12px;
  margin-top: 10px;
}
.preset-meta-main {
  font-size: 13px;
  font-weight: 650;
  color: var(--app-text);
}
.preset-meta-sub {
  font-size: 12px;
  color: var(--app-muted);
  font-variant-numeric: tabular-nums;
}
.preset-guard { margin-top: 6px; }
.gap-label { min-width: 2.5em; }
.gap-actual {
  font-variant-numeric: tabular-nums;
  color: var(--app-text);
  font-weight: 700;
}
.gap-arrow {
  margin: 0 4px;
  color: var(--app-soft);
  font-weight: 500;
}
.gap-list { display: grid; gap: 12px; }
/* 卫星仓进度列表 */
.satellite-overall { font-size: 13px; margin-bottom: 8px; }
.satellite-list { display: grid; gap: 12px; }
.satellite-item { min-width: 0; }
.satellite-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  font-size: 12.5px;
  margin-bottom: 4px;
}
.satellite-name { font-weight: 600; }
.satellite-nums { color: var(--app-muted); text-align: right; font-variant-numeric: tabular-nums; }
/* 顶部资产大类结构分布条 */
.alloc-mix-strip {
  display: flex;
  height: 12px;
  border-radius: 999px;
  overflow: hidden;
  background: var(--app-border);
  margin-bottom: 12px;
}
.alloc-mix-seg {
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: width 0.3s ease;
  min-width: 2px;
}
.alloc-mix-seg.is-equity {
  background: var(--app-up, #eb5757);
}
.alloc-mix-seg.is-defensive {
  background: var(--app-primary, #3b82f6);
}
.alloc-mix-seg.is-cash {
  background: var(--app-down, #27ae60);
}
.mix-seg-text {
  font-size: 10px;
  font-weight: 700;
  color: #fff;
  white-space: nowrap;
  line-height: 1;
  padding: 0 4px;
}
.gap-row-head {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 13px;
  font-weight: 600;
  color: var(--app-text);
  margin-bottom: 6px;
}
.gap-nums { font-weight: 500; color: var(--app-muted); font-size: 12px; }
.issue-list, .homo-list { display: grid; gap: 10px; }
.issue-item, .homo-item {
  padding: 10px 14px;
  border-radius: 10px;
  border: 1px solid var(--app-border);
  border-left: 4px solid var(--app-info);
  background: color-mix(in srgb, var(--app-surface) 92%, var(--app-bg0));
}
.issue-item.lv-warning {
  border-color: color-mix(in srgb, var(--app-warn) 35%, var(--app-border));
  border-left-color: var(--app-warn);
}
.issue-head, .homo-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-weight: 600;
  color: var(--app-text);
  margin-bottom: 4px;
}
.issue-text, .risk-text { font-size: 13px; color: var(--app-muted); line-height: 1.5; }
.liq-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 8px;
  font-size: 12px;
  color: var(--app-soft);
}
.breach-list { display: grid; gap: 10px; }
.breach-item {
  padding: 10px 14px;
  border-radius: 10px;
  border: 1px solid var(--app-border);
  border-left: 4px solid var(--app-info);
  background: color-mix(in srgb, var(--app-surface) 92%, var(--app-bg0));
}
.breach-item.lv-warning {
  border-color: color-mix(in srgb, var(--app-warn) 35%, var(--app-border));
  border-left-color: var(--app-warn);
}
.breach-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-weight: 600;
  color: var(--app-text);
  margin-bottom: 4px;
}
.breach-text { font-size: 12px; color: var(--app-muted); line-height: 1.5; }
.range-inputs { display: flex; align-items: center; gap: 6px; width: 100%; }
.range-inputs .el-input-number { width: 120px; }
.range-sep { color: var(--app-muted); }
.chart-container { height: 260px; min-height: 220px; width: 100%; }
/* ③ 段尾折叠（细分类别明细 / 纪律草稿）：默认收起，展开后卡片与段落其它区块同宽 */
.deviation-collapse {
  margin-top: 4px;
  border-top: 0;
}
.deviation-collapse :deep(.el-collapse-item__header) {
  height: auto;
  min-height: 46px;
  padding: 6px 2px;
  border-bottom: 1px solid var(--app-border);
  background: transparent;
}
.deviation-collapse :deep(.el-collapse-item__wrap) { border: none; background: transparent; }
.deviation-collapse :deep(.el-collapse-item__content) { padding: 14px 2px 2px; }
.deviation-collapse .merge-card:last-child { margin-bottom: 0; }
@media (max-width: 900px) {
  .merge-grid { grid-template-columns: 1fr; }
  .preset-row { flex-direction: column; align-items: stretch; }
  .preset-seg { width: 100%; }
}
@media (max-width: 640px) {
  .alloc-mix-strip { height: 10px; }
  .mix-seg-text { display: none; }
}
</style>
