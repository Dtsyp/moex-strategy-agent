import { useEffect, useId, useRef, useState } from 'react'
import { Segmented, Select, Spin } from 'antd'
import { useQuery } from '@tanstack/react-query'
import dayjs from 'dayjs'
import { dt, money, pct, price, server, snapshot, type Bar, type Market, type Report } from './model'

type Series = { label: string; values: (number | null)[]; color: string }
const blue = '#285cf6'
const ink = '#73839d'
const teal = '#079878'
const red = '#dc4b59'
export const logos: Record<string, string> = {
  SBER: '#18aa5b',
  GAZP: '#1179cf',
  LKOH: '#e33240',
  YDEX: '#f3472f',
  GMKN: '#2154a5',
  ROSN: '#e8ae11',
  TATN: '#198c67',
  VTBR: '#2453cf',
  MOEX: '#db343c',
  MTSS: '#dc3442',
}
export function SymbolIcon({ ticker }: { ticker: string }) {
  return (
    <span className="symbol" style={{ backgroundColor: logos[ticker] || '#435788' }}>
      {ticker === 'SBER' ? (
        <svg viewBox="0 0 24 24">
          <path
            d="M21 10a9.2 9.2 0 1 1-5-6M7 10l5 3 9-7"
            stroke="white"
            strokeWidth="2.35"
            fill="none"
            strokeLinecap="round"
          />
        </svg>
      ) : ticker === 'YDEX' ? (
        'Я'
      ) : (
        ticker.slice(0, 2)
      )}
    </span>
  )
}

export function Mini({ values }: { values: number[] }) {
  const low = Math.min(...values),
    span = Math.max(...values) - low || 1
  const points = values
    .map((p, i) => [(i * 100) / (values.length - 1), 29 - ((p - low) * 26) / span].join(','))
    .join(' ')
  return (
    <svg viewBox="0 0 100 32" className="mini" aria-hidden="true">
      <polyline
        points={points}
        fill="none"
        stroke={values.at(-1)! >= values[0] ? teal : red}
        strokeLinejoin="round"
        strokeWidth="2"
      />
    </svg>
  )
}

export function Chart({
  days,
  series,
  volumes,
  marks,
  capital = false,
}: {
  days: string[]
  series: Series[]
  volumes?: number[]
  marks?: Report['strategy']['fills']
  capital?: boolean
}) {
  const box = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(680)
  const [hover, setHover] = useState<number>()
  const uid = useId()
  useEffect(() => {
    const observer = new ResizeObserver((entries) =>
      setWidth(Math.max(232, Math.round(entries[0].contentRect.width))),
    )
    observer.observe(box.current!)
    return () => observer.disconnect()
  }, [])
  const small = width < 520,
    H = small ? 258 : 286,
    W = Math.max(150, width - (capital ? 80 : 64)),
    bottom = H - 32
  const base = bottom - (volumes ? 44 : 0)
  const values = series
    .flatMap((s) => s.values.filter((v): v is number => v != null))
    .concat(marks?.map((m) => m.price) || [])
  const top = Math.max(...values),
    min = Math.min(...values),
    delta = top - min || 1
  const low = min - delta * 0.06,
    high = top + delta * 0.06
  const x = (i: number) => 4 + ((W - 10) * i) / Math.max(days.length - 1, 1)
  const y = (v: number) => 14 + ((base - 14) * (high - v)) / (high - low)
  const last = days.length - 1
  const path = (s: Series) =>
    s.values
      .flatMap((v, i) =>
        v == null
          ? []
          : [(i === 0 || s.values[i - 1] == null ? 'M' : 'L') + x(i).toFixed(2) + ' ' + y(v).toFixed(2)],
      )
      .join(' ')
  const size = small ? 4 : 7,
    ticks = Array.from({ length: Math.min(days.length, size) }, (_, i) =>
      Math.round((last * i) / Math.max(1, Math.min(size, days.length) - 1)),
    )
  const labels = Array.from({ length: 5 }, (_, i) => low + ((high - low) * i) / 4)
  const maxVol = volumes ? Math.max(...volumes, 1) : 1
  const active = hover !== undefined && hover <= last ? hover : undefined
  const amount = (v: number) => (capital ? money(v) : price(v))
  const end = series[0].values[last]!
  const allYears = dayjs(days[last]).diff(days[0], 'year', true) > 1.25
  const index = new Map(days.map((day, i) => [day, i]))
  return (
    <div
      ref={box}
      className="plot"
      onPointerLeave={() => setHover(undefined)}
      onPointerMove={(e) => {
        const left = e.currentTarget.getBoundingClientRect().left
        setHover(Math.min(last, Math.max(0, Math.round(((e.clientX - left - 4) * last) / (W - 10)))))
      }}
    >
      <svg
        width="100%"
        height={H}
        role="img"
        aria-label={
          series.map((s) => s.label).join(', ') + ' с ' + dt(days[0]) + ' по ' + dt(days[last])
        }
      >
        <defs>
          <linearGradient id={uid} x1="0" y1="0" x2="0" y2="1">
            <stop stopColor={blue} stopOpacity=".20" />
            <stop offset="100%" stopColor={blue} stopOpacity=".01" />
          </linearGradient>
        </defs>
        {labels.map((v, i) => (
          <g key={i}>
            <path d={'M0 ' + y(v) + 'H' + W} stroke="#dfe6f0" strokeDasharray="4 4" />
            {Math.abs(y(v) - y(end)) > 19 && (
              <text x={width - 1} y={y(v) + 4} textAnchor="end">
                {amount(v)}
              </text>
            )}
          </g>
        ))}
        {volumes?.map((v, i) => (
          <rect
            key={i}
            x={x(i)}
            y={bottom - (38 * v) / maxVol}
            width={Math.max(0.5, (W / days.length) * 0.64)}
            height={(38 * v) / maxVol}
            fill="#b5c8f5"
          />
        ))}
        <path d={'M0 ' + bottom + 'H' + W} stroke="#e3e8f2" />
        {ticks.map((i) => (
          <text
            key={i}
            x={x(i)}
            y={H - 7}
            textAnchor={i === 0 ? 'start' : i === last ? 'end' : 'middle'}
          >
            {dayjs(days[i])
              .format(allYears ? 'MM.YY' : small ? 'DD.MM' : 'D MMM')
              .replace(/\.$/, '')}
          </text>
        ))}
        <path
          d={path(series[0]) + ' L' + x(last) + ' ' + base + ' L4 ' + base + 'Z'}
          fill={'url(#' + uid + ')'}
        />
        {series.map((s, i) => (
          <path
            key={i}
            d={path(s)}
            stroke={s.color}
            strokeWidth={i ? 1.8 : 2.3}
            fill="none"
            strokeLinejoin="round"
            strokeLinecap="round"
          />
        ))}
        <path d={'M0 ' + y(end) + 'H' + W} stroke={blue} opacity=".46" strokeDasharray="4 4" />
        <rect x={W + 2} y={y(end) - 11} width={width - W - 2} height={22} fill={blue} rx="5" />
        <text
          x={(W + 2 + width) / 2}
          y={y(end) + 4}
          textAnchor="middle"
          style={{ fill: 'white', fontWeight: 600 }}
        >
          {amount(end)}
        </text>
        <circle cx={x(last)} cy={y(end)} r="4" stroke="white" strokeWidth="1.5" fill={blue} />
        {marks?.map((m, i) => {
          const k = index.get(m.date)
          return (
            k !== undefined && (
              <circle
                key={i}
                cx={x(k)}
                cy={y(m.price)}
                r={days.length > 500 ? 3 : 4.5}
                fill={m.side === 'buy' ? teal : red}
                stroke="white"
                strokeWidth="1.3"
              />
            )
          )
        })}
        {active !== undefined && (
          <g>
            <path d={'M' + x(active) + ' 0 V' + bottom} stroke={ink} strokeDasharray="4 4" />
            {series.map(
              (s, i) =>
                s.values[active] != null && (
                  <circle
                    key={i}
                    cx={x(active)}
                    cy={y(s.values[active])}
                    r={4}
                    fill={s.color}
                    stroke="white"
                    strokeWidth="2"
                  />
                ),
            )}
          </g>
        )}
      </svg>
      {active !== undefined && (
        <div
          className="tooltip"
          style={x(active) < width / 2 ? { left: x(active) + 10 } : { right: width - x(active) + 10 }}
        >
          <strong>{dt(days[active])}</strong>
          {series.map((s, i) => (
            <div key={i}>
              <i style={{ background: s.color }} />
              {s.label} <b>{s.values[active] != null ? amount(s.values[active]) : '—'}</b>
            </div>
          ))}
          {marks
            ?.filter((m) => m.date === days[active])
            .map((m) => (
              <div key={m.side}>
                {m.side === 'buy' ? 'Покупка' : 'Продажа'} {price(m.price)} ₽
              </div>
            ))}
        </div>
      )}
    </div>
  )
}

export function Quotes({
  market,
  ticker,
  onChange,
  online,
}: {
  market: Market
  ticker: string
  onChange: (t: string) => void
  online: boolean
}) {
  const [range, setRange] = useState('1Г')
  const cache = useQuery({
    queryKey: ['snapshot', ticker],
    queryFn: () => snapshot(ticker),
    staleTime: Infinity,
  })
  const latest = useQuery({
    queryKey: ['bars', ticker],
    queryFn: async () => (await server.get<Bar[]>('/v1/quotes/' + ticker)).data,
    enabled: online,
    staleTime: 900000,
  })
  const rows = latest.data || cache.data || []
  const end = rows.at(-1)
  const periods: Record<string, number> = { '1М': 1, '3М': 3, '6М': 6, '1Г': 12, '3Г': 36, Все: 144 }
  const start = dayjs(end?.date).subtract(periods[range], 'month').format('YYYY-MM-DD')
  const bars = rows.filter((b) => b.date >= start)
  const delta = end ? end.close - bars[0].close : 0
  return (
    <section className="panel quotes">
      <div className="flex quote-head">
        <div className="ident">
          <SymbolIcon ticker={ticker} />
          <Select
            variant="borderless"
            value={ticker}
            showSearch={{ optionFilterProp: 'label' }}
            onChange={onChange}
            popupMatchSelectWidth={260}
            options={Object.entries(market.stocks).map(([value, s]) => ({
              value,
              label: s.name + ' · ' + value,
            }))}
          />
        </div>
        <Segmented options={Object.keys(periods)} value={range} onChange={setRange} />
      </div>
      {!end ? (
        <div className="waiting">{cache.isError ? 'Котировки не загрузились' : <Spin />}</div>
      ) : (
        <>
          <div className="quote-price">
            <strong>{price(end.close)} ₽</strong>
            <span className={delta < 0 ? 'down' : 'up'}>
              {delta >= 0 ? '↗' : '↘'} {pct((100 * delta) / bars[0].close)}
            </span>
            <small>за период</small>
          </div>
          <Chart
            days={bars.map((b) => b.date)}
            series={[{ label: 'Цена, ₽', values: bars.map((b) => b.close), color: blue }]}
            volumes={bars.map((b) => b.volume)}
          />
          <div className="stats">
            {[
              ['Минимум', price(Math.min(...bars.map((b) => b.low))) + ' ₽'],
              ['Максимум', price(Math.max(...bars.map((b) => b.high))) + ' ₽'],
              ['Сессии', bars.length],
              ['Последняя свеча', dt(end.date)],
            ].map(([key, v]) => (
              <div key={key}>
                {key}
                <b>{v}</b>
              </div>
            ))}
          </div>
        </>
      )}
    </section>
  )
}

export function ResultChart({ result }: { result: Report }) {
  const [view, setView] = useState('Капитал')
  const capital = view === 'Капитал'
  const priceView = view === 'Цена и сделки'
  const series: Series[] = priceView
    ? [
        { label: 'Цена', values: result.bars.map((b) => b.close), color: blue },
        ...Object.entries(result.indicators)
          .filter(([key]) => !key.startsWith('RSI'))
          .map(([label, values], i) => ({ label, values, color: i ? '#8e60e0' : '#e59721' })),
      ]
    : [result.strategy, result.buy_hold].map((s, i) => {
        let peak = result.costs.cash
        return {
          label: i ? 'Купить и держать' : 'Стратегия',
          color: i ? '#e59628' : blue,
          values: s.equity.map((p) => {
            peak = Math.max(peak, p.equity)
            return capital ? p.equity : 100 * (p.equity / peak - 1)
          }),
        }
      })
  return (
    <>
      <Segmented options={['Капитал', 'Просадка, %', 'Цена и сделки']} value={view} onChange={setView} />
      <div className="legend">
        {series.map((s) => (
          <span key={s.label}>
            <i style={{ background: s.color }} />
            {s.label}
          </span>
        ))}
        {priceView && (
          <>
            <span>
              <i style={{ background: teal }} />
              Покупка
            </span>
            <span>
              <i style={{ background: red }} />
              Продажа
            </span>
          </>
        )}
      </div>
      <Chart
        days={result.bars.map((b) => b.date)}
        series={series}
        marks={priceView ? result.strategy.fills : undefined}
        capital={capital}
      />
      {priceView && result.rule.strategy === 'rsi' && (
        <>
          <h3>RSI · уровни входа и выхода</h3>
          <Chart
            days={result.bars.map((b) => b.date)}
            series={[
              { label: 'RSI', values: Object.values(result.indicators)[0], color: blue },
              {
                label: 'Вход',
                values: result.bars.map(() => Number(result.rule.params.buy_below)),
                color: teal,
              },
              {
                label: 'Выход',
                values: result.bars.map(() => Number(result.rule.params.sell_above)),
                color: red,
              },
            ]}
          />
        </>
      )}
    </>
  )
}
