const usd = (digits: number) =>
  new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: digits, maximumFractionDigits: digits })

export const money = (value: number | null | undefined, digits = 0): string =>
  value === null || value === undefined ? '–' : usd(digits).format(Object.is(Math.round(value * 100), -0) ? 0 : value)

export const number = (value: number): string => new Intl.NumberFormat('en-US').format(value)

export const percent = (value: number | null | undefined): string =>
  value === null || value === undefined ? '–' : `${Math.round(value)}%`

const parts = (iso: string) => new Date(`${iso}T00:00:00Z`)

export const shortDay = (iso: string): string =>
  parts(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' })

export const longDay = (iso: string): string =>
  parts(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' })

export const count = (n: number, one: string, many = `${one}s`): string => `${number(n)} ${n === 1 ? one : many}`

/** Time until a server reaches its limit, if demand keeps growing as it has. */
export const runway = (days: number | null | undefined): string => {
  if (days === null || days === undefined) return 'Not growing'
  if (days === 0) return 'At the limit'
  return days > 365 ? 'Over a year' : count(days, 'day')
}
