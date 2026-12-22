import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Alert, Button, Collapse, Table, Tabs } from 'antd'
import { DownloadOutlined, SafetyCertificateOutlined } from '@ant-design/icons'
import { dt, money, pct, price, server, num, type Report, type News } from './model'
import { ResultChart } from './Chart'

function Publications({ ticker, date, id }: { ticker: string; date: string; id: string }) {
  const q = useQuery({
    queryKey: ['news', ticker, date, id],
    queryFn: async () =>
      (await server.get<News[]>('/v1/news/' + ticker + '/' + date, { params: { run_id: id } })).data,
  })
  if (q.isPending) return <p>Ищем публикации…</p>
  if (q.isError)
    return (
      <p>
        Источник недоступен.{' '}
        <Button type="link" onClick={() => q.refetch()}>
          Повторить
        </Button>
      </p>
    )
  return q.data.length ? (
    <>
      {q.data.map((n, i) => (
        <p key={i}>
          <a href={n.link} target="_blank" rel="noreferrer">
            {n.title}
          </a>
          <br />
          {dt(n.date)} · {n.source}
        </p>
      ))}
    </>
  ) : (
    <p>Публикаций за эти даты не найдено.</p>
  )
}

function download(report: Report) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' }),
  )
  const a = document.createElement('a')
  a.href = url
  a.download = report.rule.ticker + '-' + report.run_id + '.json'
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

const rubles = (n: number) => num(n, 2) + ' ₽'

function Dividends({ result: r }: { result: Report }) {
  const rows = r.strategy.accruals.map((event, index) => ({
    ...event,
    benchmark: r.buy_hold.accruals[index].amount,
  }))
  return (
    <>
      <p>
        Право на выплату определяется по позиции на закрытии последнего дня покупки. На графике сумма
        учитывается с первой сессии без дивиденда. День зачисления у брокера может отличаться.
      </p>
      <Table
        size="small"
        rowKey="ex_date"
        dataSource={rows}
        scroll={{ x: 670 }}
        locale={{ emptyText: 'За выбранный период дивидендных событий нет' }}
        pagination={{ pageSize: 6, hideOnSinglePage: true, showSizeChanger: false }}
        columns={[
          { title: 'Купить до¹', dataIndex: 'last_buy', render: dt },
          { title: 'Экс-дата', dataIndex: 'ex_date', render: dt },
          { title: 'Реестр', dataIndex: 'record_date', render: dt },
          {
            title: 'На акцию',
            dataIndex: 'rub_per_share',
            align: 'right',
            render: (n: number) => n.toLocaleString('ru-RU', { maximumFractionDigits: 8 }) + ' ₽',
          },
          { title: 'Стратегия', dataIndex: 'amount', align: 'right', render: rubles },
          { title: 'Удержание', dataIndex: 'benchmark', align: 'right', render: rubles },
        ]}
      />
      <p className="meta">
        ¹ Дата включительно. Без налогов и реинвестирования.{' '}
        {r.facts.dividends_until && <>Календарь по {dt(r.facts.dividends_until)}. </>}
        <a
          href="https://github.com/Dtsyp/moex-strategy-agent/blob/e19560b5565237b66925b9889706d1575b85e8e2/data/dividends.md"
          target="_blank"
          rel="noreferrer"
        >
          Методика и источники
        </a>
      </p>
    </>
  )
}

export default function Results({ result: r }: { result: Report }) {
  const [tab, setTab] = useState('graph')
  const { facts: f, strategy: s, buy_hold: b } = r
  const metrics: [string, string, string][] = [
    ['Доходность', pct(s.metrics.return_pct), pct(b.metrics.return_pct)],
    ['Макс. просадка', pct(-s.metrics.max_drawdown_pct), pct(-b.metrics.max_drawdown_pct)],
    ['Итоговый капитал', money(s.metrics.final_equity), money(b.metrics.final_equity)],
    ['Сделок', String(s.metrics.trades), String(b.metrics.trades)],
    ['Годовая доходность', pct(s.metrics.cagr_pct), pct(b.metrics.cagr_pct)],
    ['Коэффициент Шарпа', num(s.metrics.sharpe), num(b.metrics.sharpe)],
    ['Волатильность', num(s.metrics.volatility_pct) + '%', num(b.metrics.volatility_pct) + '%'],
    ['Время в акции', num(s.metrics.exposure_pct) + '%', num(b.metrics.exposure_pct) + '%'],
    [
      'Прибыльных среди закрытых',
      s.metrics.win_rate_pct == null ? '—' : num(s.metrics.win_rate_pct) + '%',
      '—',
    ],
  ]
  if (r.dividends)
    metrics.push([
      'В том числе дивиденды',
      rubles(s.metrics.dividend_income),
      rubles(b.metrics.dividend_income),
    ])
  return (
    <section className="panel report">
      <div className="flex">
        <h2>{r.rule.ticker} · Результат</h2>
        <Button icon={<DownloadOutlined />} onClick={() => download(r)}>
          JSON
        </Button>
      </div>
      <div className="meta">
        {dt(f.first_session)} — {dt(f.last_session)} · Торговых сессий · {f.sessions} ·{' '}
        {r.dividends ? 'с дивидендами' : 'без дивидендов'}
      </div>
      <div className="stats">
        {metrics.slice(0, 4).map(([l, v]) => (
          <div key={l}>
            {l}
            <b>{v}</b>
          </div>
        ))}
      </div>
      <div className="comparison">
        Доходность удержания <b>{pct(b.metrics.return_pct)}</b> · разница{' '}
        <b className={f.difference_pp >= 0 ? 'positive' : 'negative'}>
          {f.difference_pp > 0 ? '+' : ''}
          {num(f.difference_pp)} п. п.
        </b>
      </div>
      {r.dividends && (
        <div className="dividend-summary">
          <span>В том числе дивиденды</span>
          <span>
            Стратегия <b>{rubles(s.metrics.dividend_income)}</b>
          </span>
          <span>
            Удержание <b>{rubles(b.metrics.dividend_income)}</b>
          </span>
        </div>
      )}
      {[...r.verification.warnings, ...(f.rule_warnings || [])].map((t) => (
        <Alert key={t} type="warning" title={t} />
      ))}
      {r.cached_until < r.rule.end && (
        <Alert type="warning" title={'История доступна только по ' + dt(r.cached_until)} />
      )}
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          { key: 'graph', label: 'График', children: <ResultChart result={r} /> },
          {
            key: 'metrics',
            label: 'Показатели',
            children: (
              <Table
                size="small"
                pagination={false}
                dataSource={metrics}
                rowKey={(row) => row[0]}
                columns={['Метрика', 'Стратегия', 'Удержание'].map((title, i) => ({
                  title,
                  render: (_, record) => record[i],
                }))}
              />
            ),
          },
          {
            key: 'trades',
            label: 'Сделки (' + s.trades.length + ')',
            children: (
              <Table
                size="small"
                dataSource={s.trades}
                rowKey="entry_date"
                pagination={{ pageSize: 8, showSizeChanger: false }}
                scroll={{ x: 540 }}
                columns={[
                  {
                    title: 'Вход',
                    render: (_, t) => (
                      <>
                        {dt(t.entry_date)}
                        <br />
                        {price(t.entry_price)} ₽
                      </>
                    ),
                  },
                  {
                    title: 'Выход',
                    render: (_, t) =>
                      t.exit_date && t.exit_price ? (
                        <>
                          {dt(t.exit_date)}
                          <br />
                          {price(t.exit_price)} ₽
                        </>
                      ) : (
                        'Открыта'
                      ),
                  },
                  { title: 'Причина', dataIndex: 'reason' },
                  {
                    title: 'Результат',
                    render: (_, t) => (
                      <b className={t.return_pct < 0 ? 'negative' : 'positive'}>{pct(t.return_pct)}</b>
                    ),
                  },
                ]}
              />
            ),
          },
          ...(r.dividends
            ? [{ key: 'dividends', label: 'Дивиденды', children: <Dividends result={r} /> }]
            : []),
          {
            key: 'news',
            label: 'События',
            children: (
              <>
                <p>
                  Крупные движения цены. Публикации в пределах одного дня от события могут быть с ним не
                  связаны.
                </p>
                {!f.moves.length ? (
                  'Крупных движений за период нет.'
                ) : (
                  <Collapse
                    accordion
                    items={f.moves.map((m) => ({
                      key: m.date,
                      label:
                        dt(m.date) +
                        ' · ' +
                        pct(m.move_pct) +
                        (m.in_market ? ' · в позиции' : ' · вне позиции'),
                      children: <Publications ticker={r.rule.ticker} date={m.date} id={r.run_id} />,
                    }))}
                  />
                )}
              </>
            ),
          },
          {
            key: 'text',
            label: 'Разбор',
            children: (
              <>
                <b>
                  {r.explanation.source === 'llm' ? 'Пояснение модели' : 'Пояснение по расчётным данным'}
                </b>
                <p className="text">{r.explanation.text || 'Пояснение не прошло проверку.'}</p>
              </>
            ),
          },
        ]}
      />
      <Collapse
        ghost
        items={[
          {
            key: 'checks',
            label: (
              <span className="positive">
                <SafetyCertificateOutlined /> Независимая сверка пройдена · Выполнено проверок ·{' '}
                {r.verification.checks.length}
              </span>
            ),
            children: (
              <>
                {r.verification.checks.map((c) => (
                  <div key={c.name}>✓ {c.name}</div>
                ))}
                <p>
                  Капитал {money(r.costs.cash)}, комиссия {num(r.costs.fee * 100)}%, проскальзывание{' '}
                  {num(r.costs.slippage * 100)}%.{' '}
                  {r.dividends
                    ? 'Дивиденды учтены без налогов и реинвестирования.'
                    : 'Налоги и дивиденды не учтены.'}
                </p>
                <small>ID {r.run_id}</small>
              </>
            ),
          },
        ]}
      />
    </section>
  )
}
