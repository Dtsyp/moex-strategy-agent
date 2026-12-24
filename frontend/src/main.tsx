import { useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider, useMutation, useQuery } from '@tanstack/react-query'
import {
  Alert,
  Button,
  ConfigProvider,
  DatePicker,
  Drawer,
  Input,
  InputNumber,
  Modal,
  Segmented,
  Select,
  Spin,
  Switch,
  Tooltip,
} from 'antd'
import {
  ArrowRightOutlined,
  ArrowLeftOutlined,
  BookOutlined,
  CalendarOutlined,
  CheckCircleOutlined,
  EditOutlined,
  GithubOutlined,
  HistoryOutlined,
  LineChartOutlined,
  LoadingOutlined,
  PlayCircleOutlined,
  QuestionCircleOutlined,
  SettingOutlined,
  SlidersOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons'
import ru from 'antd/locale/ru_RU'
import dayjs from 'dayjs'
import 'dayjs/locale/ru'
import axios from 'axios'
import {
  dt,
  failure,
  makeId,
  modes,
  parseLabel,
  money,
  num,
  pct,
  price,
  server,
  renderApp,
  isRuntime,
  connectionError,
  titles,
  type Costs,
  type Draft,
  type Market,
  type Report,
  type Rule,
} from './model'
import { Mini, Quotes, SymbolIcon } from './Chart'
import Results from './Report'
import './style.css'

dayjs.locale('ru')
const client = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
})
const repo = 'https://github.com/Dtsyp/moex-strategy-agent'
const examples: Record<string, string> = {
  price_ma: 'Держать Сбербанк, пока цена закрытия выше 50-дневной средней. С 2023 по 2025 год.',
  ma_cross: 'Лукойл, пересечение EMA 12 и 26, за 2024–2025 годы.',
  rsi: 'Газпром, покупать при RSI(14) ниже 30, продавать выше 70. За 2025 год.',
  breakout: 'Норникель, пробой максимума за 35 дней, выход ниже минимума за 12 дней. В 2025 году.',
  buy_hold: 'Яндекс, купить и держать, стоп 6%, тейк 15%. За 2025 год.',
}
const initial: Rule = {
  ticker: 'SBER',
  strategy: 'price_ma',
  start: '2023-01-01',
  end: '2025-12-31',
  params: { window: 50, ma: 'sma' },
}
const costDefault: Costs = { cash: 100000, fee: 0.0005, slippage: 0.001 }
const key = 'moex-agent:history-v1'
type Saved = { dividends?: boolean; rule: Rule; costs: Costs; at: string; profit: number }
function recent(): Saved[] {
  try {
    return JSON.parse(localStorage.getItem(key) || '[]')
  } catch {
    return []
  }
}
const costNames: Record<string, string> = {
  cash: 'Стартовый капитал, ₽',
  fee: 'Комиссия, %',
  slippage: 'Проскальзывание, %',
}
const exitNames: Record<string, string> = {
  stop_loss_pct: 'Стоп, %',
  stop_price: 'Стоп, ₽',
  take_profit_pct: 'Тейк, %',
  confirm: 'Закрытий подряд',
}
const labels: Record<string, string> = {
  dates: 'последние 3 года',
  end_date: 'до сегодня',
  confirm: 'одно закрытие',
  strategy: 'купить и держать',
}

function App() {
  const { data, error, refetch, isFetching } = useQuery({
    queryKey: ['market'],
    queryFn: async () => {
      const { data } = await axios.get<Market>('./market.json', { timeout: 20000 })
      if (!data?.stocks?.SBER?.prices?.length || !data?.strategies?.price_ma?.defaults)
        throw new Error('Invalid market')
      return data
    },
    staleTime: Infinity,
  })
  if (error)
    return (
      <Alert
        type="error"
        title="Не удалось загрузить справочник акций."
        description={connectionError(error, './market.json')}
        action={<Button loading={isFetching} onClick={() => refetch()}>Повторить загрузку</Button>}
      />
    )
  if (!data)
    return (
      <div className="waiting">
        <Spin size="large" />
      </div>
    )
  return <Connected market={data} />
}

function Connected({ market }: { market: Market }) {
  // A static mirror or a custom API must establish its own connection.
  const embedded = server.defaults.baseURL === '/' && isRuntime(market.runtime)
    ? market.runtime
    : undefined
  const path = embedded ? './market.json' : '/v1/runtime'
  const api = useQuery({
    queryKey: ['runtime', path],
    initialData: embedded,
    networkMode: 'always',
    queryFn: async () => {
      const config = embedded
        ? (await axios.get<Market>(path, { timeout: 20000 })).data?.runtime
        : (await server.get<unknown>(path, { timeout: 20000 })).data
      if (!isRuntime(config)) throw new Error('Invalid runtime')
      return config
    },
    staleTime: 60000,
    retry: false,
    refetchInterval: (query) => (query.state.status === 'error' ? 15000 : false),
    refetchOnReconnect: 'always',
    refetchOnWindowFocus: true,
  })
  return (
    <Workspace
      market={market}
      model={api.isSuccess ? api.data.model : null}
      provider={api.data?.provider}
      connecting={api.isFetching}
      online={api.isSuccess}
      retry={() => api.refetch()}
      offline={api.isError ? connectionError(api.error, path) : null}
    />
  )
}
function Workspace({
  market,
  model,
  provider,
  connecting,
  online,
  retry,
  offline,
}: {
  market: Market
  model?: string | null
  provider?: string | null
  connecting: boolean
  online: boolean
  offline: string | null
  retry: () => void
}) {
  const { stocks, strategies } = market
  const [ticker, setTicker] = useState('SBER')
  const [text, setText] = useState(examples.price_ma)
  const [history, setHistory] = useState<string[]>([])
  const [answer, setAnswer] = useState('')
  const [manual, setManual] = useState(false)
  const [rule, setRule] = useState<Rule>(initial)
  const [draft, setDraft] = useState<Draft>()
  const [id, setId] = useState(makeId)
  const [costs, setCosts] = useState(costDefault)
  const [dividends, setDividends] = useState(true)
  const [saved, setSaved] = useState(recent)
  const [modal, setModal] = useState('')
  const [mode, setMode] = useState('hybrid')
  const [llm, setLlm] = useState(false)
  const [report, setReport] = useState<Report>()
  const [showExits, setExits] = useState(false)
  const reportEl = useRef<HTMLDivElement>(null)
  const spec = strategies[rule.strategy]
  const marketDay = stocks.SBER.last
  const list = Object.entries(stocks).map(([value, s]) => ({ value, label: s.name + ' · ' + value }))
  // reset() alone does not cancel the callbacks of a pending mutation.
  const revision = useRef(0)
  const nextRevision = () => ++revision.current
  function clearReport() {
    nextRevision()
    setReport(undefined)
    run.reset()
  }
  function changeRule(v: Rule) {
    setRule(v)
    setTicker(v.ticker)
    clearReport()
  }
  function reset() {
    setDraft(undefined)
    setAnswer('')
    setHistory([])
    clearReport()
    setId(makeId())
    parse.reset()
  }
  function input(value: string) {
    reset()
    setText(value)
    setManual(false)
  }
  function edit(next: Rule) {
    changeRule(next)
    setManual(true)
    setExits(!!next.exits && Object.keys(next.exits).length > 0)
  }
  function example(kind: string) {
    input(examples[kind])
    setTicker(['SBER', 'LKOH', 'GAZP', 'GMKN', 'YDEX'][Object.keys(examples).indexOf(kind)])
  }
  const handleNetworkFailure = (error: Error) => {
    if (axios.isAxiosError(error) && (!error.response || error.response.status >= 500)) retry()
  }
  const parse = useMutation({
    networkMode: 'always',
    onError: handleNetworkFailure,
    onMutate: nextRevision,
    mutationFn: async (turns: string[]) =>
      (
        await server.post<Draft>('/v1/parse', {
          history: turns,
          mode: model ? mode : 'rules',
          run_id: id,
        })
      ).data,
    onSuccess: (data, turns, current) => {
      if (current !== revision.current || data.run_id !== id) return
      setHistory(turns)
      setDraft(data)
      setAnswer('')
      if (data.include_dividends !== undefined) setDividends(data.include_dividends)
      if (data.rule) changeRule(data.rule)
    },
  })
  const run = useMutation({
    networkMode: 'always',
    onError: handleNetworkFailure,
    onMutate: nextRevision,
    mutationFn: async () =>
      (
        await server.post<Report>('/v1/backtest', {
          run_id: id,
          rule,
          ...costs,
          confirmed: true,
          include_dividends: dividends,
          use_llm: !!model && llm,
        })
      ).data,
    onSuccess: (r, _, current) => {
      if (current !== revision.current || r.run_id !== id) return
      if (r.verification.status !== 'passed') return
      setReport(r)
      const next = [
        {
          rule: r.rule,
          costs: r.costs,
          dividends: r.dividends,
          at: new Date().toISOString(),
          profit: r.strategy.metrics.return_pct,
        },
        ...saved,
      ].slice(0, 12)
      setSaved(next)
      try {
        localStorage.setItem(key, JSON.stringify(next))
      } catch {
        /* private browsing */
      }
      if (window.innerWidth < 900)
        requestAnimationFrame(() => reportEl.current?.scrollIntoView({ behavior: 'smooth' }))
    },
  })
  const busy = run.isPending || parse.isPending
  const ready = manual || draft?.status === 'ready'
  const [offset, setOffset] = useState(0)
  const popular = ['SBER', 'GAZP', 'LKOH', 'YDEX', 'GMKN', 'ROSN']
  const tickers = [...popular, ...Object.keys(stocks).filter((t) => !popular.includes(t))]
  const order = [...tickers.slice(offset), ...tickers.slice(0, offset)]
  function selectChart(t: string) {
    setTicker(t)
    if (ready && rule.ticker !== t) {
      reset()
      edit({ ...rule, ticker: t })
    } else if (!draft && !manual) {
      // Only rewrite an untouched example, never the user's own wording.
      for (const sample of Object.values(examples)) {
        const original = Object.values(stocks).find((s) => sample.includes(s.name))
        if (original && text === sample.replace(original.name, stocks[ticker].name)) {
          input(sample.replace(original.name, stocks[t].name))
          break
        }
      }
    }
  }
  const follow = () => {
    if (answer.trim() && !busy)
      parse.mutate(draft?.missing?.includes('check') ? [answer.trim()] : [...history, answer.trim()])
  }
  const err = parse.error || run.error
  const directLink = renderApp && (
    <a href={renderApp} target="_blank" rel="noopener noreferrer">
      Открыть приложение на Render
    </a>
  )
  return (
    <>
      <header>
        <div className="wrap flex">
          <div className="brand">
            <img src="./mark.svg" width="35" height="35" alt="" />
            MOEX <span>Strategy Agent</span>
          </div>
          <nav>
            <button className="selected" onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })}>
              <LineChartOutlined /> Бэктест
            </button>
            <button onClick={() => setModal('history')}>
              <HistoryOutlined /> История
            </button>
          </nav>
          <div className="right">
            <Button
              type="text"
              icon={<QuestionCircleOutlined />}
              onClick={() => setModal('help')}
              aria-label="Как это работает"
            >
              <span className="wide">Как это работает</span>
            </Button>
            <a href={repo} target="_blank" rel="noreferrer" aria-label="GitHub">
              <GithubOutlined />
            </a>
          </div>
        </div>
      </header>
      <main className="wrap">
        <div className="flex page-title">
          <h1>Бэктест стратегии</h1>
          <div className="data-label">
            <span className="dot" />
            MOEX ISS <span className="divider" /> <CalendarOutlined /> Снимок от {dt(marketDay)}
          </div>
        </div>
        <div className="workspace">
          <section className="panel editor">
            <div className="flex">
              <h2>Торговое правило</h2>
              <Tooltip title="Условия расчёта">
                <Button
                  aria-label="Условия расчёта"
                  type="text"
                  icon={<SettingOutlined />}
                  disabled={busy}
                  onClick={() => setModal('cost')}
                />
              </Tooltip>
            </div>
            <ConfigProvider componentDisabled={busy}>
              <Segmented
                block
                size="large"
                options={[
                  { label: 'Текстом', value: 'text', icon: <EditOutlined /> },
                  { label: 'Параметры', value: 'params', icon: <SlidersOutlined /> },
                ]}
                value={manual ? 'params' : 'text'}
                onChange={(v) => {
                  reset()
                  if (v === 'params') edit({ ...rule, ticker })
                  else setManual(false)
                }}
              />
              {!manual ? (
                <>
                  {!ready ? (
                    <>
                      <div className="flex field-title">
                        <label htmlFor="prompt">Описание стратегии</label>
                        <button
                          disabled={busy || !text}
                          onClick={() => {
                            input('')
                            document.getElementById('prompt')?.focus()
                          }}
                        >
                          Очистить
                        </button>
                      </div>
                      <Input.TextArea
                        id="prompt"
                        value={text}
                        rows={3}
                        maxLength={1500}
                        onChange={(e) => input(e.target.value)}
                        placeholder="Укажите акцию, условия покупки и продажи, период"
                      />
                      {draft?.status === 'clarify' ? (
                        <div className="clarify">
                          <p>{draft.question}</p>
                          <Input
                            value={answer}
                            placeholder="Ваш ответ"
                            onChange={(e) => setAnswer(e.target.value)}
                            onPressEnter={follow}
                            maxLength={1500}
                          />
                        </div>
                      ) : (
                        <>
                          <div className="examples-label">
                            <ThunderboltOutlined /> Примеры правил
                          </div>
                          <div className="chips">
                            {Object.keys(examples).map((k) => (
                              <button
                                key={k}
                                disabled={busy}
                                className={text === examples[k] ? 'chosen' : ''}
                                onClick={() => example(k)}
                              >
                                {titles[k]}
                              </button>
                            ))}
                          </div>
                        </>
                      )}
                      {draft && ['unsupported', 'error'].includes(draft.status) && (
                        <Alert type="warning" title={draft.message} />
                      )}
                    </>
                  ) : (
                    <div className="preview">
                      <div className="flex">
                        <b>
                          <CheckCircleOutlined /> Правило распознано
                        </b>
                        <Button type="link" onClick={() => reset()}>
                          К тексту
                        </Button>
                      </div>
                      <p>{draft?.description}</p>
                      <b>
                        {dt(rule.start)} — {dt(rule.end)}
                      </b>
                      {!!draft?.assumed?.length && (
                        <p className="meta">
                          По умолчанию ·{' '}
                          {draft.assumed
                            .map((k) => labels[k] || spec.params[k]?.label + ' — ' + rule.params[k])
                            .join(', ')}
                        </p>
                      )}
                      {draft?.notes?.map((t) => (
                        <p key={t}>{t}</p>
                      ))}
                      <Button icon={<EditOutlined />} onClick={() => edit(rule)}>
                        Изменить параметры
                      </Button>
                    </div>
                  )}
                </>
              ) : (
                <>
                  <label>Акция</label>
                  <Select
                    value={rule.ticker}
                    showSearch={{ optionFilterProp: 'label' }}
                    options={list}
                    onChange={(v) => changeRule({ ...rule, ticker: v })}
                  />
                  <label>Тип стратегии</label>
                  <Select
                    value={rule.strategy}
                    options={Object.entries(strategies).map(([value, s]) => ({ value, label: s.title }))}
                    onChange={(strategy) =>
                      changeRule({ ...rule, strategy, params: strategies[strategy].defaults })
                    }
                  />
                  <small>{spec.idea}</small>
                  <div className="fields">
                    {Object.entries(spec.params).map(([k, p]) => (
                      <label key={k}>
                        {p.label}
                        <InputNumber
                          value={Number(rule.params[k])}
                          precision={0}
                          min={p.low}
                          max={p.high}
                          onChange={(n) =>
                            changeRule({ ...rule, params: { ...rule.params, [k]: n ?? p.default } })
                          }
                        />
                      </label>
                    ))}
                    {rule.params.ma && (
                      <label>
                        Тип средней
                        <Select
                          value={String(rule.params.ma)}
                          options={[
                            { value: 'sma', label: 'SMA' },
                            { value: 'ema', label: 'EMA' },
                          ]}
                          onChange={(ma) => changeRule({ ...rule, params: { ...rule.params, ma } })}
                        />
                      </label>
                    )}
                  </div>
                  <label>Период расчёта</label>
                  <DatePicker.RangePicker
                    value={[dayjs(rule.start), dayjs(rule.end)]}
                    allowClear={false}
                    minDate={dayjs('2018-01-01')}
                    maxDate={dayjs()}
                    format="DD.MM.YYYY"
                    onChange={(d) => {
                      if (d?.[0] && d[1])
                        changeRule({
                          ...rule,
                          start: d[0].format('YYYY-MM-DD'),
                          end: d[1].format('YYYY-MM-DD'),
                        })
                    }}
                  />
                  <div className="flex exits">
                    <b>Стоп и тейк-профит</b>
                    <Switch
                      checked={showExits}
                      onChange={(v) => {
                        setExits(v)
                        if (!v) changeRule({ ...rule, exits: {} })
                      }}
                    />
                  </div>
                  {showExits && (
                    <div className="fields">
                      {Object.entries(exitNames).map(([k, l]) => (
                        <label key={k}>
                          {l}
                          <InputNumber
                            precision={k === 'confirm' ? 0 : 2}
                            min={k === 'confirm' ? 1 : 0}
                            max={
                              k === 'confirm'
                                ? 10
                                : k === 'stop_loss_pct'
                                  ? 90
                                  : k === 'take_profit_pct'
                                    ? 500
                                    : 1000000
                            }
                            value={rule.exits?.[k] ?? (k === 'confirm' ? 1 : 0)}
                            onChange={(n) => {
                              const exits = { ...rule.exits }
                              if (n) exits[k] = n
                              else delete exits[k]
                              changeRule({ ...rule, exits })
                            }}
                          />
                        </label>
                      ))}
                    </div>
                  )}
                </>
              )}
              <div className="actions">
                <button
                  className="cost-summary"
                  title="Капитал · комиссия · проскальзывание"
                  disabled={busy}
                  onClick={() => setModal('cost')}
                >
                  <SlidersOutlined /> {money(costs.cash)} · {num(costs.fee * 100)}% ·{' '}
                  {num(costs.slippage * 100)}% <EditOutlined />
                </button>
                <label className="flex dividend-switch">
                  <span>Учитывать дивиденды</span>
                  <Switch
                    size="small"
                    aria-label="Учитывать дивиденды"
                    checked={dividends}
                    onChange={(next) => {
                      setDividends(next)
                      clearReport()
                    }}
                  />
                </label>
                {!ready && model && mode !== 'rules' && provider === 'NeuralDeep' && (
                  <small>
                    Текст запроса получит NeuralDeep. Не указывайте личные данные. Разбор без модели
                    доступен в условиях расчёта.
                  </small>
                )}
                {ready && model && llm && provider === 'NeuralDeep' && (
                  <small>NeuralDeep получит факты расчёта для выбора темы пояснения.</small>
                )}
                {err && (
                  <Alert
                    type="error"
                    title={failure(err)}
                    description={!offline && axios.isAxiosError(err) && !err.response && directLink}
                  />
                )}
                {!online && !offline && (
                  <small>Сервер запускается. Первый запрос может занять около минуты.</small>
                )}
                {ready ? (
                  <Button
                    type="primary"
                    size="large"
                    icon={<PlayCircleOutlined />}
                    loading={run.isPending}
                    onClick={() => {
                      clearReport()
                      run.mutate()
                    }}
                  >
                    {report ? 'Пересчитать' : 'Подтвердить и запустить'}
                  </Button>
                ) : (
                  <Button
                    type="primary"
                    size="large"
                    icon={<ArrowRightOutlined />}
                    iconPlacement="end"
                    loading={parse.isPending}
                    disabled={busy || !text.trim() || (draft?.status === 'clarify' && !answer.trim())}
                    onClick={() =>
                      draft?.status === 'clarify' ? follow() : parse.mutate([text.trim()])
                    }
                  >
                    {draft?.status === 'clarify' ? 'Ответить' : 'Разобрать правило'}
                  </Button>
                )}
                <small>
                  {manual
                    ? 'Ручной ввод'
                    : draft
                      ? parseLabel(draft)
                      : 'Выбрано · ' + modes[model ? mode : 'rules']}
                  {' · '}Дневные свечи · {dividends ? 'Без налогов и реинвестирования' : 'Без дивидендов'}
                </small>
              </div>
            </ConfigProvider>
          </section>
          <div ref={reportEl} className="output">
            {report ? (
              <Results key={report.run_id} result={report} />
            ) : (
              <Quotes
                market={market}
                ticker={ticker}
                onChange={busy ? () => {} : selectChart}
                online={online}
              />
            )}
          </div>
        </div>
        {offline && (
          <Alert
            type="warning"
            title="Нет связи с сервером. Повторяем подключение автоматически. Введённые данные сохранены на странице."
            description={<>{offline} {directLink}</>}
            action={<Button loading={connecting} onClick={retry}>Подключиться</Button>}
          />
        )}
        <div className="flex overview">
          <div>
            <h2>Обзор рынка</h2>
            <small>Изменение за 30 сессий</small>
          </div>
          <div className="arrows">
            <Button
              aria-label="Предыдущие акции"
              icon={<ArrowLeftOutlined />}
              onClick={() => setOffset((offset + tickers.length - 1) % tickers.length)}
            />
            <Button
              aria-label="Следующие акции"
              icon={<ArrowRightOutlined />}
              onClick={() => setOffset((offset + 1) % tickers.length)}
            />
          </div>
        </div>
        <div className="tiles">
          {order.slice(0, 6).map((t) => {
            const s = stocks[t],
              p = s.prices.at(-1)!,
              d = 100 * (p / s.prices[0] - 1)
            return (
              <button
                className={'tile ' + (!report && ticker === t ? 'active' : '')}
                key={t}
                disabled={busy}
                onClick={() => {
                  clearReport()
                  selectChart(t)
                  reportEl.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
                }}
              >
                <span className="flex">
                  <span className="ident">
                    <SymbolIcon ticker={t} />
                    {t}
                  </span>
                  <Mini values={s.prices} />
                </span>
                <span className="flex">
                  <b>{price(p)} ₽</b>
                  <span className={d < 0 ? 'negative' : 'positive'}>{pct(d)}</span>
                </span>
              </button>
            )
          })}
        </div>
        <footer className="flex">
          <span>Исторический расчёт. Не является инвестиционной рекомендацией.</span>
          <span>
            {!online && !offline && <LoadingOutlined />} {model ? 'Настроена модель ' + model : online ? 'Модель не настроена' : ''}{' '}
            {draft && <Tooltip title={id}>· ID {id.slice(0, 8)}</Tooltip>}
          </span>
        </footer>
      </main>
      <Drawer
        title="История расчётов"
        open={modal === 'history'}
        onClose={() => setModal('')}
        size={405}
      >
        <p>
          Последние 12 запусков в этом браузере. Выберите запись, чтобы открыть параметры и повторить
          расчёт.
        </p>
        {saved.map((s) => (
          <button
            key={s.at}
            className="saved"
            disabled={busy}
            onClick={() => {
              reset()
              edit(s.rule)
              setCosts(s.costs)
              setDividends(s.dividends ?? false)
              setModal('')
            }}
          >
            <b>
              {s.rule.ticker} · {titles[s.rule.strategy]}
            </b>{' '}
            {pct(s.profit)}
            <br />
            {dt(s.rule.start)} — {dt(s.rule.end)} · {s.dividends ? 'С дивидендами' : 'Без дивидендов'}
          </button>
        ))}
        {!saved.length ? (
          'История пока пуста.'
        ) : (
          <Button
            onClick={() => {
              setSaved([])
              localStorage.removeItem(key)
            }}
          >
            Очистить историю
          </Button>
        )}
      </Drawer>
      <Modal
        title="Условия расчёта"
        open={modal === 'cost'}
        onCancel={() => setModal('')}
        footer={
          <Button type="primary" onClick={() => setModal('')}>
            Готово
          </Button>
        }
      >
        {(['cash', 'fee', 'slippage'] as const).map((k) => (
          <label className="flex setting" key={k}>
            {costNames[k]}
            <InputNumber
              value={costs[k] * (k === 'cash' ? 1 : 100)}
              min={k === 'cash' ? 10000 : 0}
              max={k === 'cash' ? 100000000 : 1}
              precision={k === 'cash' ? 0 : 2}
              step={k === 'cash' ? 10000 : 0.01}
              onChange={(n) => {
                if (n != null) {
                  setCosts({ ...costs, [k]: n / (k === 'cash' ? 1 : 100) })
                  clearReport()
                }
              }}
            />
          </label>
        ))}
        <p>
          Комиссия и проскальзывание применяются при каждой покупке и продаже. Вне позиции деньги не
          приносят процентов.
        </p>
        {model && (
          <>
            {provider === 'NeuralDeep' && (
              <p>Для работы без NeuralDeep выберите «Правила» и отключите выбор темы пояснения.</p>
            )}
            <label className="flex setting">
              Разбор
              <Select
                options={Object.entries(modes).map(([value, label]) => ({ value, label }))}
                value={mode}
                onChange={(v) => {
                  setMode(v)
                  reset()
                }}
              />
            </label>
            <label className="flex setting">
              Модель выбирает тему пояснения
              <Switch
                checked={llm}
                onChange={(v) => {
                  setLlm(v)
                  clearReport()
                }}
              />
            </label>
          </>
        )}
        <Button
          type="link"
          onClick={() => {
            setCosts(costDefault)
            setDividends(true)
            clearReport()
          }}
        >
          Вернуть стандартные условия
        </Button>
      </Modal>
      <Modal
        title="Как проверить стратегию"
        open={modal === 'help'}
        onCancel={() => setModal('')}
        footer={null}
      >
        <p>
          Введите своё правило или выберите пример. Укажите одну из 24 акций, условия входа и выхода и
          период. В режиме «Параметры» можно заполнить форму вручную.
        </p>
        <p>
          График котировок справа показывает историю инструмента. Его масштаб не меняет период расчёта.
          После подтверждения на этом месте появится отчёт.
        </p>
        <p>
          Сигнал формируется на закрытии, исполнение происходит на следующем открытии. Сравнение с
          удержанием использует те же издержки. Лоты и налоги не учитываются.
        </p>
        <p>
          Дивиденды начисляются по количеству акций на закрытии последнего дня покупки с правом на
          выплату. На обеих кривых сумма появляется в первую сессию без дивиденда и не используется для
          следующих покупок. Фактическая дата поступления денег может отличаться.
        </p>
        <p>
          Для средней нужны данные до первой сессии. У YDEX история начинается в июле 2024 года.
          Выбирайте более поздние даты, если данных для прогрева не хватает.
        </p>
        <p>
          Обзор рынка построен по снимку MOEX ISS от {dt(marketDay)}. Свежие свечи загружаются при
          открытии графика и расчёте. Если источник недоступен, проверьте последнюю дату в отчёте.
        </p>
        <a href={repo + '#readme'} target="_blank" rel="noreferrer">
          <BookOutlined /> Методика и исходный код
        </a>
      </Modal>
    </>
  )
}
createRoot(document.getElementById('root')!).render(
  <ConfigProvider
    locale={ru}
    theme={{
      token: {
        colorPrimary: '#2859f5',
        colorText: '#17243d',
        fontFamily: 'Inter, sans-serif',
        borderRadius: 9,
        colorBorder: '#dbe2ee',
        controlHeight: 39,
      },
      components: {
        Segmented: { trackBg: '#f1f4f9', itemSelectedColor: '#2252db' },
        Button: { primaryShadow: 'none' },
      },
    }}
  >
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>
  </ConfigProvider>,
)
