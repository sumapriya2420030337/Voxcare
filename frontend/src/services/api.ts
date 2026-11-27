import type { Activity, Appointment, Doctor, Slot } from '../types'

const BASE = import.meta.env.VITE_API_URL || 'http://localhost:8000'

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...options?.headers },
  })
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: 'Request failed' }))
    const detail = body.detail
    const message = typeof detail === 'string'
      ? detail
      : Array.isArray(detail)
        ? detail.map(item => item.msg).filter(Boolean).join('. ')
        : 'Request failed'
    throw new Error(message || 'Request failed')
  }
  return response.json()
}

export const api = {
  health: () => request<{ status: string }>(`/api/health`),
  clinicTime: () => request<{ date: string; time: string; timezone: string }>(`/api/clinic/time`),
  doctors: (specialty = '', search = '') =>
    request<Doctor[]>(`/api/doctors?specialty=${encodeURIComponent(specialty)}&search=${encodeURIComponent(search)}`),
  doctor: (id: number) => request<Doctor>(`/api/doctors/${id}`),
  availability: (id: number, appointmentDate: string) =>
    request<Slot[]>(`/api/doctors/${id}/availability?appointment_date=${encodeURIComponent(appointmentDate)}`),
  appointments: (status = '', doctorId = '', upcoming = false) => {
    const params = new URLSearchParams()
    if (status) params.set('status', status)
    if (doctorId) params.set('doctor_id', doctorId)
    if (upcoming) params.set('upcoming', 'true')
    return request<Appointment[]>(`/api/appointments?${params.toString()}`)
  },
  createAppointment: (body: {
    doctor_id: number
    slot_id: number
    patient_name: string
    caller_phone: string
    consultation_reason: string
    appointment_date: string
    start_time: string
    confirmed: boolean
  }) =>
    request<Appointment>(`/api/appointments`, { method: 'POST', body: JSON.stringify(body) }),
  cancelAppointment: (id: number, callerPhone: string) =>
    request<Appointment>(`/api/appointments/${id}/cancel`, {
      method: 'POST',
      body: JSON.stringify({ caller_phone: callerPhone, confirmed: true }),
    }),
  stats: () => request<{ total_doctors: number; todays_appointments: number; available_slots: number; completed_appointments: number }>(`/api/dashboard/stats`),
  activity: () => request<Activity[]>(`/api/activity`),
  status: () => request<Record<string, string>>(`/api/settings/status`),
  createVoiceSession: () => request<{ session_id: string }>(`/api/voice/sessions`, { method: 'POST', body: '{}' }),
  endVoiceSession: (id: string) => request<{ status: string }>(`/api/voice/sessions/${id}/end`, {
    method: 'POST',
    body: '{}',
    keepalive: true,
  }),
}

export function websocketUrl(path: string) {
  const url = new URL(BASE)
  const protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${protocol}//${url.host}${path}`
}
