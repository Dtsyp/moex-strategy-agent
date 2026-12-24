import axios from 'axios'
import dayjs from 'dayjs'
export type Stock = { name: string; first: string; last: string; prices: number[] }
export type Spec = {
  title: string
  idea: string
  example: string
  params: Record<string, { label: string; low: number; high: number; default: number }>
  defaults: Record<string, number | string>
}
export type Market = { stocks: Record<string, Stock>; strategies: Record<string, Spec>; runtime?: unknown }
type Runtime = { status: 'ok'; model: string | null; provider: string | null }
export function isRuntime(value: unknown): value is Runtime {
  if (!value || typeof value !== 'object') return false
  const r = value as Partial<Runtime>
  return r.status === 'ok' &&
    (r.model === null || (typeof r.model === 'string' && r.model.length > 0)) &&
    (r.provider === null || typeof r.provider === 'string')
}
export type Rule = {
  ticker: string
  start: string
  end: string
  strategy: string
  params: Spec['defaults']
  exits?: Record<string, number>
}
export type Bar = {
  date: string
  open: number
  high: number
  low: number
  close: number
  volume: number
}
export type Costs = { cash: number; fee: number; slippage: number }
type Inference = {
  model?: string
  response_model?: string
  retried?: boolean
  limited?: boolean
}
export type Draft = Inference & {
  include_dividends?: boolean
  run_id: string
  status: 'ready' | 'clarify' | 'unsupported' | 'error'
  mode: string
  rule?: Rule
  description?: string
  missing?: string[]
  question?: string
  message?: string
  notes?: string[]
  assumed?: string[]
  llm_error?: string
}
type Metrics = {
  dividend_income: number
  return_pct: number
  max_drawdown_pct: number
  trades: number
  final_equity: number
  exposure_pct: number
  win_rate_pct: number | null
  cagr_pct: number | null
  sharpe: number | null
  volatility_pct: number
}
type Trade = {
  entry_date: string
  exit_date: string | null
  entry_price: number
  exit_price: number | null
  reason: string
  return_pct: number
}
type Portfolio = {
  accruals: {
    last_buy: string
    ex_date: string
    record_date: string
    rub_per_share: number
    qty: number
    amount: number
  }[]
  equity: { date: string; equity: number; in_market: boolean }[]
  trades: Trade[]
  metrics: Metrics
  fills: { date: string; side: 'buy' | 'sell'; price: number }[]
}
export type Report = {
  dividends: boolean
  run_id: string
  rule: Rule
  description: string
  bars: Bar[]
  indicators: Record<string, (number | null)[]>
  costs: Costs
  strategy: Portfolio
  buy_hold: Portfolio
  cached_until: string
  explanation: Inference & {
    source: string
    text: string | null
    focus?: string
    fallback?: boolean
  }
  verification: { status: string; checks: { name: string; ok: boolean }[]; warnings: string[] }
  facts: {
    dividends_until?: string
    sessions: number
    first_session: string
    last_session: string
    difference_pp: number
    rule_warnings?: string[]
    moves: { date: string; move_pct: number; in_market: boolean }[]
  }
}
export type News = { source: string; link: string; date: string; title: string }
const renderOrigin = 'https://moex-strategy-api.onrender.com'
const isPages = window.location.origin === 'https://dtsyp.github.io'
export const renderApp = isPages && !import.meta.env.VITE_API_URL ? renderOrigin + '/app/' : null
export const server = axios.create({
  baseURL:
    import.meta.env.VITE_API_URL ||
    (import.meta.env.DEV ? 'http://127.0.0.1:8090' : isPages ? renderOrigin : '/'),
  // Two model attempts of up to 60 seconds, plus quotes and calculation.
  timeout: 180000,
})
export const num = (n: number | null, d = 2) =>
  n == null ? '—' : n.toLocaleString('ru-RU', { minimumFractionDigits: d, maximumFractionDigits: d })
export const price = (n: number) => num(n, n < 1 ? 4 : n < 10 ? 3 : 2)
export const money = (n: number) => num(n, 0) + ' ₽'
export const pct = (n: number | null) => (n == null ? '—' : (n > 0 ? '+' : '') + num(n) + '%')
export const dt = (day: string) => dayjs(day).format('DD.MM.YYYY')
export const makeId = () => crypto.randomUUID().replaceAll('-', '')
export function connectionError(e: unknown, path: string) {
  let reason = 'неверный формат ответа'
  if (axios.isAxiosError(e)) {
    if (e.response) reason = 'HTTP ' + e.response.status
    else if (e.code === 'ECONNABORTED' || e.code === 'ETIMEDOUT') reason = 'истекло время ожидания'
    else reason = navigator.onLine ? 'браузер не получил ответ' : 'браузер вне сети'
    if (e.code && /^[A-Z0-9_]{1,32}$/.test(e.code)) reason += ' (' + e.code + ')'
  }
  return path + ' · ' + reason
}
export const failure = (e: unknown) => {
  const detail = axios.isAxiosError(e) ? e.response?.data?.detail : null
  return typeof detail === 'string'
    ? detail
    : detail
      ? 'Проверьте параметры правила и диапазоны значений.'
      : connectionError(e, axios.isAxiosError(e) && e.config?.url === '/v1/parse' ? '/v1/parse' : '/v1/backtest')
}
export async function snapshot(ticker: string): Promise<Bar[]> {
  const { data } = await axios.get<string>('./data/' + ticker + '.csv', { responseType: 'text' })
  return data
    .trim()
    .split('\n')
    .slice(1)
    .map((line) => {
      const [date, ...row] = line.split(',')
      const [open, high, low, close, volume] = row.map(Number)
      return { date, open, high, low, close, volume }
    })
}
export const titles: Record<string, string> = {
  price_ma: 'Цена и средняя',
  ma_cross: 'Две средние',
  rsi: 'RSI',
  breakout: 'Пробой канала',
  buy_hold: 'Купить и держать',
}
export const modes: Record<string, string> = {
  rules: 'Правила',
  hybrid: 'LLM + правила',
  llm: 'LLM с проверкой',
}

function attribution(result: Inference) {
  return [
    result.model && 'Запрошенная модель — ' + result.model,
    result.response_model && 'ID модели в ответе — ' + result.response_model,
    result.retried && (result.limited ? 'Попытка повтора' : 'Повторный запрос'),
  ].filter(Boolean)
}

export function parseLabel(draft: Draft) {
  const parts = [modes[draft.mode] || 'Режим не указан']
  if (draft.limited) {
    parts.push(draft.mode === 'rules' ? 'Лимит модели исчерпан. Разбор по правилам' : 'Достигнут лимит модели')
  } else if (draft.mode === 'rules') {
    if (draft.llm_error) parts.push('Резервный разбор после ошибки модели')
    else if (!draft.model) parts.push('Без вызова модели')
  } else if (draft.llm_error || draft.status === 'error') {
    parts.push('Ошибка модели')
  } else if (!draft.model) {
    parts.push('Вызов модели не подтверждён')
  }
  return [...parts, ...attribution(draft)].join(' · ')
}

const topics: Record<string, string> = {
  comparison: 'сравнение с удержанием',
  drawdown: 'просадка',
  lag: 'отставание от удержания',
  whipsaw: 'короткие сделки с убытком',
  exposure: 'время в позиции',
  dividends: 'дивиденды',
}

export function explanationLabel(result: Report['explanation']) {
  if (!result.text) return 'Пояснение недоступно'
  let title = 'Шаблон по расчётным данным'
  if (result.source === 'llm') {
    const topic = result.focus && topics[result.focus]
    title = topic
      ? 'Модель выбрала тему «' + topic + '». Текст составлен по расчётным данным'
      : 'Источник пояснения — LLM'
  } else if (result.fallback) {
    title = result.limited ? 'Достигнут лимит модели. Показан шаблон' : 'Выбор темы недоступен. Показан резервный шаблон'
  }
  return [title, ...attribution(result)].join(' · ')
}
