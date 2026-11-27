import { useEffect, useRef, useState } from 'react'
import { BrowserRouter, NavLink, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from '@tanstack/react-query'
import { motion, AnimatePresence } from 'framer-motion'
import { Activity as ActivityIcon, CalendarDays, ChevronRight, Clock3, MessageCircle, Mic, Phone, PhoneOff, Search, Send, ShieldCheck, Square, Stethoscope, Users, Wifi, WifiOff, X } from 'lucide-react'
import { api, websocketUrl } from './services/api'
import type { Appointment, Doctor, Slot } from './types'
import './App.css'

const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 10_000, retry: 1 } } })

function Brand() {
  return <div className="brand"><span className="brand-mark"><Stethoscope size={18} /></span><span>VoxCare</span></div>
}

function Layout({ children }: { children: React.ReactNode }) {
  const [connected, setConnected] = useState(true)
  const qc = useQueryClient()
  useEffect(() => { api.health().then(() => setConnected(true)).catch(() => setConnected(false)) }, [])
  useEffect(() => {
    const socket = new WebSocket(websocketUrl('/ws/voice/dashboard-sync'))
    socket.onmessage = event => {
      const message = JSON.parse(event.data)
      if (message.type === 'appointment_changed') {
        qc.invalidateQueries({ queryKey: ['appointments'] })
        qc.invalidateQueries({ queryKey: ['stats'] })
        qc.invalidateQueries({ queryKey: ['activity'] })
        qc.invalidateQueries({ queryKey: ['availability'] })
        qc.invalidateQueries({ queryKey: ['overview-availability'] })
      }
    }
    return () => socket.close()
  }, [qc])
  return <div className="app-shell">
    <header className="topbar">
      <Brand />
      <nav className="nav-links" aria-label="Primary navigation">
        <NavLink to="/" end>Overview</NavLink><NavLink to="/doctors">Doctors</NavLink><NavLink to="/appointments">Appointments</NavLink><NavLink to="/settings">Settings</NavLink>
      </nav>
      <div className={`system-status ${connected ? '' : 'offline'}`}>{connected ? <Wifi size={14} /> : <WifiOff size={14} />}<span>{connected ? 'System online' : 'Backend offline'}</span></div>
    </header>
    <main className="page-content">{children}</main>
  </div>
}

function formatTime(value: string) {
  const [h, m] = value.split(':').map(Number)
  return new Date(2000, 0, 1, h, m).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
}
function formatDate(value: string) { return new Date(`${value}T12:00:00`).toLocaleDateString([], { month: 'short', day: 'numeric', year: 'numeric' }) }
function dateInputValue(value = new Date()) {
  const year = value.getFullYear()
  const month = String(value.getMonth() + 1).padStart(2, '0')
  const day = String(value.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

function Overview() {
  const { data: stats } = useQuery({ queryKey: ['stats'], queryFn: api.stats })
  const { data: doctors } = useQuery({ queryKey: ['doctors'], queryFn: () => api.doctors() })
  const { data: clinicTime } = useQuery({ queryKey: ['clinic-time'], queryFn: api.clinicTime })
  const todayValue = clinicTime?.date ?? dateInputValue()
  const { data: availabilityByDoctor } = useQuery({
    queryKey: ['overview-availability', doctors?.map(doctor => doctor.id), todayValue],
    queryFn: async () => Promise.all((doctors ?? []).map(async doctor => [
      doctor.id,
      await api.availability(doctor.id, todayValue),
    ] as const)),
    enabled: Boolean(doctors?.length),
  })
  const { data: appointments } = useQuery({ queryKey: ['appointments'], queryFn: () => api.appointments('Confirmed') })
  const { data: activity } = useQuery({ queryKey: ['activity'], queryFn: api.activity })
  const [callOpen, setCallOpen] = useState(false)
  const [chatOpen, setChatOpen] = useState(false)

  const [today] = useState(() => new Date().toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' }))
  const cards = [
    ['Total doctors', stats?.total_doctors ?? '—', Users, 'blue'],
    ["Today's appointments", stats?.todays_appointments ?? '—', CalendarDays, 'teal'],
    ['Available slots', stats?.available_slots ?? '—', Clock3, 'amber'],
  ] as const
  return <div className="overview">
    <section className="welcome-row"><div><p className="eyebrow">CLINIC OVERVIEW</p><h1>Good evening.</h1><p className="subtitle">Here&apos;s what&apos;s happening at your clinic today.</p></div><div className="date-chip"><CalendarDays size={15} />{today}</div></section>
    <section className="stats-row">{cards.map(([label, value, Icon, tone]) => <div className="stat-card" key={label}><div className={`stat-icon ${tone}`}><Icon size={17} /></div><div><strong>{value}</strong><span>{label}</span></div></div>)}</section>
    <section className="dashboard-grid">
      <div className="left-stack">
        <article className="card receptionist-card">
          <div className="card-heading"><div><p className="eyebrow">AI RECEPTIONIST</p><h2>VoxCare Assistant</h2></div><span className="live-pill"><span />Ready</span></div>
          <div className="receptionist-body"><div className="assistant-avatar"><Stethoscope size={28} /></div><div className="receptionist-copy"><p>Voice connection is ready.</p><span>Ask to check availability, book, or cancel.</span></div></div>
          <div className="receptionist-actions">
            <button className="primary-button" onClick={() => setCallOpen(true)}><Phone size={17} />Try a Call</button>
            <button className="secondary-button chat-launch" onClick={() => setChatOpen(true)}><MessageCircle size={16} />Chat with AI</button>
          </div>
        </article>
        <article className="card activity-card"><div className="card-heading"><h2>Recent activity</h2><ActivityIcon size={16} /></div><div className="activity-list">
          {(activity?.length ? activity : []).slice(0, 3).map(item => <div className="activity-item" key={item.id}><span className={`activity-dot ${item.event_type.includes('cancel') ? 'cancel' : ''}`} /><div><strong>{item.description}</strong><small>{new Date(item.created_at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}</small></div></div>)}
          {!activity?.length && <div className="empty-inline">No recent clinic activity</div>}
        </div></article>
      </div>
      <div className="right-stack">
        <article className="card availability-card"><div className="card-heading"><div><p className="eyebrow">TODAY</p><h2>Doctor availability</h2></div><NavLink className="text-link" to="/doctors">View all <ChevronRight size={14} /></NavLink></div><div className="doctor-list">
          {(doctors ?? []).slice(0, 4).map(doctor => {
            const slots = availabilityByDoctor?.find(([id]) => id === doctor.id)?.[1] ?? []
            const available = slots.filter(slot => slot.status === 'available')
            return <div className="doctor-row" key={doctor.id}><div className="doctor-initial">{doctor.name.replace('Dr. ', '').split(' ').map(p => p[0]).join('')}</div><div className="doctor-info"><strong>{doctor.name}</strong><span>{doctor.specialty}</span></div><span className="slot-count">{availabilityByDoctor ? `${available.length} available${available[0] ? ` · ${formatTime(available[0].start_time)}` : ''}` : 'Checking…'}</span></div>
          })}
          {!doctors?.length && <div className="empty-inline">No doctors available</div>}
        </div></article>
        <article className="card appointments-card"><div className="card-heading"><div><p className="eyebrow">UPCOMING</p><h2>Appointments</h2></div><NavLink className="text-link" to="/appointments">View all <ChevronRight size={14} /></NavLink></div><div className="appointment-table">
          {(appointments ?? []).slice(0, 4).map(item => <div className="appointment-row" key={item.id}><div className="patient-mini"><strong>{item.patient_name ?? 'Legacy patient'}</strong><span>{item.caller_phone}</span></div><div><strong>{item.doctor_name}</strong><span>{item.specialty}</span></div><time>{formatTime(item.start_time)}</time><span className="status confirmed"><span />Confirmed</span></div>)}
          {!appointments?.length && <div className="empty-inline">No upcoming appointments</div>}
        </div></article>
      </div>
    </section>
    <AnimatePresence>{callOpen && <CallModal onClose={() => setCallOpen(false)} />}</AnimatePresence>
    <AnimatePresence>{chatOpen && <ChatModal onClose={() => setChatOpen(false)} />}</AnimatePresence>
  </div>
}

function DoctorCard({ doctor, selectedDate, isOpen, onToggle, onBook }: {
  doctor: Doctor
  selectedDate: string
  isOpen: boolean
  onToggle: () => void
  onBook: (doctor: Doctor, slot: Slot) => void
}) {
  const { data: slots, isLoading, isError } = useQuery({
    queryKey: ['availability', doctor.id, selectedDate],
    queryFn: () => api.availability(doctor.id, selectedDate),
    enabled: isOpen,
  })
  return <article className={`doctor-card ${isOpen ? 'expanded' : ''}`} key={doctor.id}>
    <div className="doctor-card-top"><div className="large-avatar">{doctor.name.replace('Dr. ', '').split(' ').map(p => p[0]).join('')}</div><span className="active-badge"><span />Active</span></div>
    <h2>{doctor.name}</h2><p className="specialty">{doctor.specialty}</p><p className="qualification">{doctor.qualification}</p><div className="doctor-meta"><span><ShieldCheck size={14} />{doctor.experience}</span><span><Clock3 size={14} />{doctor.consultation_duration} min consultation</span></div>
    <button className="secondary-button slots-toggle" onClick={onToggle} aria-expanded={isOpen}>{isOpen ? 'Hide slots' : 'View slots'}</button>
    {isOpen && <section className="availability-panel" aria-label={`${doctor.name} availability`}>
      <h3>Appointments for {formatDate(selectedDate)}</h3>
      {isLoading && <p className="slot-message">Loading availability…</p>}
      {isError && <p className="slot-message slot-error">Could not load availability. Try again.</p>}
      {!isLoading && !isError && !slots?.length && <p className="slot-message">No appointment slots are available on this date.</p>}
      {!!slots?.length && <div className="slot-grid">{slots.map(slot => <button
        key={slot.slot_id}
        className={`slot-button ${slot.status}`}
        disabled={slot.status !== 'available'}
        aria-label={`${formatTime(slot.start_time)} ${slot.status === 'booked' ? 'booked' : 'available'}`}
        onClick={() => onBook(doctor, slot)}
      >{formatTime(slot.start_time)}<span>{slot.status === 'booked' ? 'Booked' : 'Available'}</span></button>)}</div>}
    </section>}
  </article>
}

type BookingDetails = { patientName: string; phone: string; reason: string }

function BookingDialog({ doctor, slot, onClose, onConfirm }: {
  doctor: Doctor
  slot: Slot
  onClose: () => void
  onConfirm: (details: BookingDetails) => Promise<Appointment>
}) {
  const [patientName, setPatientName] = useState('')
  const [phone, setPhone] = useState('')
  const [reason, setReason] = useState('')
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [stage, setStage] = useState<'details' | 'summary' | 'success'>('details')
  const [bookedAppointment, setBookedAppointment] = useState<Appointment | null>(null)
  const review = (event: React.FormEvent) => {
    event.preventDefault()
    const errors: Record<string, string> = {}
    if (patientName.trim().length < 2) errors.patientName = 'Enter the patient’s full name.'
    if (patientName.trim().length > 120) errors.patientName = 'Name must be 120 characters or fewer.'
    const phoneDigits = phone.replace(/\D/g, '')
    if (phoneDigits.length < 10 || phoneDigits.length > 15) errors.phone = 'Enter a phone number containing 10 to 15 digits.'
    if (!reason.trim()) errors.reason = 'Enter a reason for the consultation.'
    if (reason.trim().length > 500) errors.reason = 'Reason must be 500 characters or fewer.'
    setFieldErrors(errors)
    setError('')
    if (Object.keys(errors).length) return
    setStage('summary')
  }
  const confirmBooking = async () => {
    if (saving) return
    setError('')
    setSaving(true)
    try {
      setBookedAppointment(await onConfirm({ patientName: patientName.trim(), phone, reason: reason.trim() }))
      setStage('success')
    }
    catch (err) { setError(err instanceof Error ? err.message : 'Booking failed. Please try again.') }
    finally { setSaving(false) }
  }
  return <motion.div className="dialog-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
    <motion.div className="dialog" role="dialog" aria-modal="true" aria-labelledby="booking-title" initial={{ scale: .96 }} animate={{ scale: 1 }}>
      {stage === 'success' && bookedAppointment ? <>
        <div className="dialog-icon booking-success"><ShieldCheck size={20} /></div><h2 id="booking-title">Appointment confirmed</h2>
        <div className="booking-summary"><strong>{bookedAppointment.patient_name}</strong><span>{bookedAppointment.caller_phone}</span><span>{doctor.name} · {doctor.specialty}</span><span>{formatDate(slot.appointment_date)} at {formatTime(slot.start_time)} · {doctor.consultation_duration}-minute consultation</span><span>Reason: {bookedAppointment.consultation_reason}</span></div>
        <p className="confirmation-number">Confirmation #{bookedAppointment.id}</p>
        <div className="dialog-actions"><button className="primary-button dialog-primary" onClick={onClose}>Done</button></div>
      </> : stage === 'details' ? <form onSubmit={review}>
        <div className="dialog-icon"><CalendarDays size={20} /></div><h2 id="booking-title">Confirm appointment</h2>
        <p>{doctor.name} · {doctor.specialty}<br />{formatDate(slot.appointment_date)} at {formatTime(slot.start_time)} · {doctor.consultation_duration}-minute consultation</p>
        <label htmlFor="booking-patient-name">Patient full name<input id="booking-patient-name" value={patientName} onChange={event => { setPatientName(event.target.value); setFieldErrors(current => ({ ...current, patientName: '' })) }} autoComplete="name" maxLength={120} aria-required="true" aria-invalid={Boolean(fieldErrors.patientName)} aria-describedby={fieldErrors.patientName ? 'booking-patient-name-error' : undefined} /></label>
        {fieldErrors.patientName && <div id="booking-patient-name-error" className="field-error">{fieldErrors.patientName}</div>}
        <label htmlFor="booking-phone">Patient phone number<input id="booking-phone" type="tel" value={phone} onChange={event => { setPhone(event.target.value); setFieldErrors(current => ({ ...current, phone: '' })) }} placeholder="Enter 10–15 digit phone number" autoComplete="tel" maxLength={24} aria-required="true" aria-invalid={Boolean(fieldErrors.phone)} aria-describedby={fieldErrors.phone ? 'booking-phone-error' : undefined} /></label>
        {fieldErrors.phone && <div id="booking-phone-error" className="field-error">{fieldErrors.phone}</div>}
        <label htmlFor="booking-reason">Reason for consultation<textarea id="booking-reason" value={reason} onChange={event => { setReason(event.target.value); setFieldErrors(current => ({ ...current, reason: '' })) }} rows={3} maxLength={500} aria-required="true" aria-invalid={Boolean(fieldErrors.reason)} aria-describedby={fieldErrors.reason ? 'booking-reason-error' : undefined} /></label>
        {fieldErrors.reason && <div id="booking-reason-error" className="field-error">{fieldErrors.reason}</div>}
        <div className="dialog-actions"><button type="button" className="secondary-button" onClick={onClose}>Back</button><button type="submit" className="primary-button dialog-primary">Review booking</button></div>
      </form> : <>
        <div className="dialog-icon"><CalendarDays size={20} /></div><h2 id="booking-title">Review your appointment</h2>
        <div className="booking-summary"><strong>{patientName.trim()}</strong><span>{phone.trim()}</span><span>{doctor.name} · {doctor.specialty}</span><span>{formatDate(slot.appointment_date)} at {formatTime(slot.start_time)} · {doctor.consultation_duration}-minute consultation</span><span>Reason: {reason.trim()}</span></div>
        {error && <div className="form-error" role="alert">{error}</div>}
        <p className="confirmation-prompt">Review these details, then explicitly confirm to book.</p>
        <div className="dialog-actions"><button type="button" className="secondary-button" onClick={() => setStage('details')} disabled={saving}>Edit details</button><button type="button" className="primary-button dialog-primary" onClick={confirmBooking} disabled={saving}>{saving ? 'Booking…' : 'Confirm appointment'}</button></div>
      </>}
    </motion.div>
  </motion.div>
}

function DoctorsPage() {
  const [search, setSearch] = useState('')
  const [specialty, setSpecialty] = useState('')
  const [selectedDateOverride, setSelectedDateOverride] = useState<string | null>(null)
  const [expandedDoctor, setExpandedDoctor] = useState<number | null>(null)
  const [booking, setBooking] = useState<{ doctor: Doctor; slot: Slot } | null>(null)
  const qc = useQueryClient()
  const { data: clinicTime } = useQuery({ queryKey: ['clinic-time'], queryFn: api.clinicTime })
  const { data: allDoctors } = useQuery({ queryKey: ['doctors'], queryFn: () => api.doctors() })
  const selectedDate = selectedDateOverride ?? clinicTime?.date ?? dateInputValue()
  const { data: doctors, isLoading, isError } = useQuery({ queryKey: ['doctors', specialty, search], queryFn: () => api.doctors(specialty, search) })
  const specialties = [...new Set((allDoctors ?? []).map(doctor => doctor.specialty))].sort()
  const confirmBooking = async (details: BookingDetails) => {
    if (!booking) throw new Error('Select an appointment slot first')
    const appointment = await api.createAppointment({
      doctor_id: booking.doctor.id,
      slot_id: booking.slot.slot_id,
      patient_name: details.patientName,
      caller_phone: details.phone,
      consultation_reason: details.reason,
      appointment_date: booking.slot.appointment_date,
      start_time: booking.slot.start_time,
      confirmed: true,
    })
    await Promise.all([
      qc.invalidateQueries({ queryKey: ['appointments'] }),
      qc.invalidateQueries({ queryKey: ['availability', booking.doctor.id, booking.slot.appointment_date], exact: true }),
      qc.invalidateQueries({ queryKey: ['overview-availability'] }),
      qc.invalidateQueries({ queryKey: ['stats'] }),
      qc.invalidateQueries({ queryKey: ['activity'] }),
    ])
    return appointment
  }
  return <div className="inner-page"><div className="page-title"><div><p className="eyebrow">CLINIC DIRECTORY</p><h1>Doctors</h1></div></div>
    <div className="toolbar"><label className="search-box"><Search size={16} /><input value={search} onChange={e => setSearch(e.target.value)} placeholder="Search doctors" /></label><select value={specialty} onChange={e => setSpecialty(e.target.value)} aria-label="Filter specialty"><option value="">All specialties</option>{specialties.map(item => <option key={item}>{item}</option>)}</select><label className="date-filter"><CalendarDays size={15} /><span>Date · {clinicTime?.timezone ?? 'clinic local'}</span><input aria-label="Appointment date" type="date" min={clinicTime?.date ?? dateInputValue()} value={selectedDate} onChange={event => setSelectedDateOverride(event.target.value)} /></label></div>
    {isLoading && <div className="loading-grid">{[1,2,3].map(i => <div className="skeleton" key={i} />)}</div>}{isError && <div className="error-state">Could not load doctors.</div>}
    {!isLoading && !isError && !doctors?.length && <div className="empty-doctors">No active doctors match your search.</div>}
    <div className="doctor-grid">{(doctors ?? []).map(doctor => <DoctorCard doctor={doctor} selectedDate={selectedDate} key={doctor.id} isOpen={expandedDoctor === doctor.id} onToggle={() => setExpandedDoctor(expandedDoctor === doctor.id ? null : doctor.id)} onBook={(selectedDoctor, slot) => setBooking({ doctor: selectedDoctor, slot })} />)}</div>
    <AnimatePresence>{booking && <BookingDialog doctor={booking.doctor} slot={booking.slot} onClose={() => setBooking(null)} onConfirm={confirmBooking} />}</AnimatePresence>
  </div>
}

function AppointmentsPage() {
  const qc = useQueryClient()
  const [status, setStatus] = useState('')
  const [doctorId, setDoctorId] = useState('')
  const [phoneSearch, setPhoneSearch] = useState('')
  const [cancelPhone, setCancelPhone] = useState('')
  const [cancelItem, setCancelItem] = useState<Appointment | null>(null)
  const [error, setError] = useState('')
  const { data: appointments, isLoading, isError } = useQuery({ queryKey: ['appointments', status, doctorId], queryFn: () => api.appointments(status === 'Upcoming' ? '' : status, doctorId, status === 'Upcoming') })
  const { data: doctors } = useQuery({ queryKey: ['doctors'], queryFn: () => api.doctors() })
  const cancel = async () => {
    if (!cancelItem || !cancelPhone) { setError('Phone number is required'); return }
    try {
      await api.cancelAppointment(cancelItem.id, cancelPhone)
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['appointments'] }),
        qc.invalidateQueries({ queryKey: ['stats'] }),
        qc.invalidateQueries({ queryKey: ['activity'] }),
        qc.invalidateQueries({ queryKey: ['availability'] }),
        qc.invalidateQueries({ queryKey: ['overview-availability'] }),
      ])
      setCancelItem(null); setCancelPhone(''); setError('')
    } catch (err) { setError(err instanceof Error ? err.message : 'Cancellation failed') }
  }
  const visible = (appointments ?? []).filter(item =>
    item.caller_phone.includes(phoneSearch.replace(/\D/g, '').slice(-4)) || !phoneSearch,
  )
  return <div className="inner-page"><div className="page-title"><div><p className="eyebrow">SCHEDULE</p><h1>Appointments</h1></div></div>
    <div className="toolbar"><label className="search-box"><Search size={16} /><input value={phoneSearch} onChange={e => setPhoneSearch(e.target.value)} placeholder="Search phone ending" /></label><select value={status} onChange={e => setStatus(e.target.value)} aria-label="Filter appointments"><option value="">All appointments</option><option>Upcoming</option><option>Confirmed</option><option>Cancelled</option><option>Completed</option></select><select value={doctorId} onChange={e => setDoctorId(e.target.value)} aria-label="Filter doctor"><option value="">All doctors</option>{(doctors ?? []).map(d => <option value={d.id} key={d.id}>{d.name}</option>)}</select></div>
    <div className="table-card"><table><thead><tr><th>ID</th><th>Patient</th><th>Doctor</th><th>Specialty</th><th>Date</th><th>Time</th><th>Duration</th><th>Status</th><th /></tr></thead><tbody>{visible.map(item => <tr key={item.id}><td>#{item.id}</td><td><div className="patient-cell"><strong>{item.patient_name ?? 'Legacy patient'}</strong><span>{item.caller_phone}</span><small>{item.consultation_reason ?? 'Reason not recorded'}</small></div></td><td>{item.doctor_name}</td><td>{item.specialty}</td><td>{formatDate(item.appointment_date)}</td><td>{formatTime(item.start_time)}</td><td>{item.consultation_duration} min</td><td><span className={`table-status ${item.status.toLowerCase()}`}>{item.status}</span></td><td>{item.can_cancel && <button className="icon-button" title="Cancel appointment" aria-label={`Cancel appointment ${item.id}`} onClick={() => { setCancelItem(item); setError('') }}><X size={15} /></button>}</td></tr>)}</tbody></table>{isLoading && <div className="empty-table">Loading appointments…</div>}{isError && <div className="empty-table error-text">Could not load appointments. Please try again.</div>}{!isLoading && !isError && !visible.length && <div className="empty-table">No appointments found</div>}</div>
    <AnimatePresence>{cancelItem && <motion.div className="dialog-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}><motion.div className="dialog" role="dialog" aria-modal="true" initial={{ scale: .96 }} animate={{ scale: 1 }}><div className="dialog-icon"><X size={20} /></div><h2>Cancel appointment?</h2><p>{cancelItem.doctor_name} · {formatDate(cancelItem.appointment_date)} at {formatTime(cancelItem.start_time)}<br />{cancelItem.consultation_duration}-minute consultation</p><label>Verify patient phone number<input type="tel" value={cancelPhone} onChange={e => setCancelPhone(e.target.value)} placeholder="Enter the full phone number" autoComplete="tel" /></label>{error && <div className="form-error" role="alert">{error}</div>}<div className="dialog-actions"><button className="secondary-button" onClick={() => { setCancelItem(null); setCancelPhone(''); setError('') }}>Keep appointment</button><button className="danger-button" onClick={cancel}>Confirm cancellation</button></div></motion.div></motion.div>}</AnimatePresence>
  </div>
}

function SettingsPage() {
  const { data, isLoading } = useQuery({ queryKey: ['settings'], queryFn: api.status, refetchInterval: 30_000 })
  const items = [['Backend API', data?.backend, ShieldCheck], ['SQLite database', data?.database, ShieldCheck], ['Groq LLM', data?.groq, ActivityIcon], ['ElevenLabs STT', data?.stt, Mic], ['ElevenLabs TTS', data?.tts, Phone]] as const
  return <div className="inner-page settings-page"><div className="page-title"><div><p className="eyebrow">CONFIGURATION</p><h1>Settings</h1></div></div><div className="settings-grid">
    <article className="settings-card"><h2>System connections</h2>{items.map(([label, value, Icon]) => <div className="setting-row" key={label}><div className="setting-label"><span><Icon size={16} /></span><strong>{label}</strong></div><span className={`connection-status ${value === 'online' || value === 'connected' || value === 'configured' ? 'good' : 'warn'}`}>{(value || 'checking').replaceAll('_', ' ')}</span></div>)}</article>
    <article className="settings-card"><h2>Model configuration</h2><dl><dt>Groq model</dt><dd>{data?.groq_model || 'Loading…'}</dd><dt>ElevenLabs STT</dt><dd>{data?.elevenlabs_stt_model || 'Loading…'}</dd><dt>ElevenLabs TTS</dt><dd>{data?.elevenlabs_tts_model || 'Loading…'}</dd></dl>{isLoading && <div className="skeleton settings-skeleton" />}</article>
  </div></div>
}

type Transcript = { role: 'caller' | 'assistant' | 'system'; text: string; timestamp: string }

function ChatModal({ onClose }: { onClose: () => void }) {
  const [state, setState] = useState<'connecting' | 'connected' | 'disconnected' | 'error'>('connecting')
  const [messages, setMessages] = useState<Transcript[]>([])
  const [draft, setDraft] = useState('')
  const [thinking, setThinking] = useState(false)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const socketRef = useRef<WebSocket | null>(null)

  useEffect(() => {
    let disposed = false
    let sessionId = ''
    let intentionallyClosed = false
    let socket: WebSocket | null = null

    const connect = async () => {
      try {
        const session = await api.createVoiceSession()
        sessionId = session.session_id
        if (disposed) { void api.endVoiceSession(sessionId).catch(() => undefined); return }
        socket = new WebSocket(websocketUrl(`/ws/voice/${sessionId}`))
        socketRef.current = socket
        socket.onopen = () => {
          if (disposed) return
          setState('connected')
          setMessages([{ role: 'system', text: 'Connected. Ask about doctors, available times, booking, or cancellation.', timestamp: new Date().toISOString() }])
        }
        socket.onmessage = event => {
          let message: { type?: string; text?: string; timestamp?: string }
          try { message = JSON.parse(event.data) }
          catch {
            setError('Received an unreadable response from the assistant.')
            setThinking(false)
            return
          }
          if (message.type === 'caller' || message.type === 'assistant' || message.type === 'system') {
            setMessages(current => [...current, {
              role: message.type as Transcript['role'],
              text: message.text ?? '',
              timestamp: message.timestamp ?? new Date().toISOString(),
            }])
          } else if (message.type === 'error') {
            setError(message.text ?? 'The assistant could not process that message.')
            setThinking(false)
          }
          if (message.type === 'assistant') setThinking(false)
        }
        socket.onerror = () => {
          if (!disposed) {
            setState('error')
            setError('The chat connection failed. Check the backend connection and retry.')
            setThinking(false)
          }
        }
        socket.onclose = () => {
          if (!disposed && !intentionallyClosed) {
            setState('disconnected')
            setError('The chat connection was interrupted. Retry to start a new conversation.')
            setThinking(false)
          }
        }
      } catch (connectionError) {
        if (!disposed) {
          setState('error')
          setError(connectionError instanceof Error ? connectionError.message : 'Could not start the chat session.')
        }
      }
    }

    void connect()
    return () => {
      disposed = true
      intentionallyClosed = true
      socket?.close()
      socketRef.current = null
      if (sessionId) void api.endVoiceSession(sessionId).catch(() => undefined)
    }
  }, [attempt])

  const send = (event: React.FormEvent) => {
    event.preventDefault()
    const text = draft.trim()
    const socket = socketRef.current
    if (!text || !socket || socket.readyState !== WebSocket.OPEN || thinking) return
    setError('')
    setThinking(true)
    setDraft('')
    try { socket.send(JSON.stringify({ type: 'caller_transcript', text })) }
    catch {
      setThinking(false)
      setError('The message could not be sent because the connection closed. Retry the chat.')
    }
  }

  return <motion.div className="call-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
    <motion.div className="chat-modal" role="dialog" aria-modal="true" aria-labelledby="chat-title" initial={{ y: 16, scale: .98 }} animate={{ y: 0, scale: 1 }}>
      <header className="chat-header">
        <div className="call-avatar"><Stethoscope size={26} /></div>
        <div><h2 id="chat-title">Chat with VoxCare</h2><p>{state === 'connected' ? 'Connected' : state === 'connecting' ? 'Connecting…' : 'Connection unavailable'}</p></div>
        <button className="call-close" onClick={onClose} aria-label="Close chat"><X size={18} /></button>
      </header>
      <div className="chat-messages" aria-live="polite">
        {messages.map((item, index) => <div className={`message ${item.role}`} key={`${item.timestamp}-${index}`}><span>{item.role === 'caller' ? 'You' : item.role === 'assistant' ? 'VoxCare' : 'System'}</span><p>{item.text}</p></div>)}
        {thinking && <div className="thinking-indicator" role="status">VoxCare is thinking…</div>}
        {!messages.length && state === 'connecting' && <div className="thinking-indicator" role="status">Connecting to the assistant…</div>}
      </div>
      {error && <div className="call-error" role="alert">{error}</div>}
      {state === 'connected' ? <form className="chat-composer" onSubmit={send}>
        <label className="visually-hidden" htmlFor="chat-message">Message the AI assistant</label>
        <input id="chat-message" value={draft} onChange={event => setDraft(event.target.value)} placeholder="Type a message…" maxLength={2000} autoComplete="off" disabled={thinking} />
        <button type="submit" className="chat-send" aria-label="Send message" disabled={!draft.trim() || thinking}><Send size={17} /></button>
      </form> : <div className="chat-footer"><button className="secondary-button" onClick={() => { setState('connecting'); setError(''); setThinking(false); setMessages([]); setAttempt(value => value + 1) }}>Retry connection</button></div>}
    </motion.div>
  </motion.div>
}

function CallModal({ onClose }: { onClose: () => void }) {
  const [state, setState] = useState<'connecting' | 'ready' | 'requesting' | 'listening' | 'transcribing' | 'thinking' | 'speaking' | 'ending' | 'ended' | 'error'>('connecting')
  const [duration, setDuration] = useState(0)
  const [transcript, setTranscript] = useState<Transcript[]>([])
  const [error, setError] = useState('')
  const transcriptEndRef = useRef<HTMLDivElement | null>(null)
  const socketRef = useRef<WebSocket | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const recorderRef = useRef<MediaRecorder | null>(null)
  const durationTimerRef = useRef<number | undefined>(undefined)
  const turnIdRef = useRef(0)
  const sessionRef = useRef('')
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const endingRef = useRef(false)
  const recordingRequestedRef = useRef(false)
  const processingRef = useRef(false)
  const playingRef = useRef(false)
  const playbackStartedRef = useRef(false)
  const greetingAudioHandledRef = useRef(false)
  const submittedTurnsRef = useRef(new Set<number>())
  const cleanupPromiseRef = useRef<Promise<void> | null>(null)
  const endedSessionsRef = useRef(new Set<string>())
  const reportedErrorsRef = useRef(new Set<string>())
  const terminateRef = useRef<((nextState: 'ended' | 'error') => Promise<void>) | null>(null)
  const startRecordingRef = useRef<(() => Promise<void>) | null>(null)
  const stopRecordingRef = useRef<(() => void) | null>(null)

  useEffect(() => {
    transcriptEndRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'end' })
  }, [transcript])

  useEffect(() => {
    let disposed = false
    let isMounted = true
    endingRef.current = false
    recordingRequestedRef.current = false
    processingRef.current = false
    playingRef.current = false
    playbackStartedRef.current = false
    greetingAudioHandledRef.current = false
    submittedTurnsRef.current.clear()
    turnIdRef.current = 0
    cleanupPromiseRef.current = null
    sessionRef.current = ''

    const logVoiceEvent = (event: string, turnId: number, details: Record<string, number> = {}) => {
      console.info('[VoxCare voice]', {
        event,
        turnId,
        timestamp: new Date().toISOString(),
        ...details,
      })
    }

    const showError = (message: string) => {
      if (!message) return
      if (isMounted) setError(message)
      if (!reportedErrorsRef.current.has(message)) {
        reportedErrorsRef.current.add(message)
        if (isMounted) {
          setTranscript(current => [...current, {
            role: 'system',
            text: message,
            timestamp: new Date().toISOString(),
          }])
        }
      }
    }

    const endBackendSession = async (sessionId: string) => {
      if (!sessionId || endedSessionsRef.current.has(sessionId)) return
      endedSessionsRef.current.add(sessionId)
      try {
        await api.endVoiceSession(sessionId)
      } catch {
        showError('The call ended, but the backend could not confirm session cleanup.')
      }
    }

    const stopTracks = (stream: MediaStream | null) => {
      if (!stream) return
      stream.getTracks().forEach(track => track.stop())
    }

    const releaseMicrophone = (stream: MediaStream) => {
      if (streamRef.current === stream) streamRef.current = null
      stopTracks(stream)
    }

    const setReadyWhenIdle = () => {
      if (endingRef.current || processingRef.current || playingRef.current) return
      recordingRequestedRef.current = false
      playbackStartedRef.current = false
      if (isMounted) setState('ready')
    }

    const terminate = (nextState: 'ended' | 'error') => {
      if (cleanupPromiseRef.current) return cleanupPromiseRef.current
      endingRef.current = true
      if (isMounted) setState('ending')

      if (durationTimerRef.current !== undefined) window.clearInterval(durationTimerRef.current)
      recordingRequestedRef.current = false
      startRecordingRef.current = null
      stopRecordingRef.current = null

      const recorder = recorderRef.current
      recorderRef.current = null
      if (recorder) {
        recorder.ondataavailable = null
        recorder.onstop = null
        recorder.onerror = null
        if (recorder.state !== 'inactive') recorder.stop()
      }

      const stream = streamRef.current
      streamRef.current = null
      stopTracks(stream)

      const audio = audioRef.current
      audioRef.current = null
      if (audio) {
        audio.onended = null
        audio.onerror = null
        audio.pause()
        audio.removeAttribute('src')
        audio.load()
      }
      playingRef.current = false
      processingRef.current = false
      playbackStartedRef.current = false

      const socket = socketRef.current
      socketRef.current = null
      if (socket) {
        socket.onopen = null
        socket.onmessage = null
        socket.onerror = null
        socket.onclose = null
        if (socket.readyState === WebSocket.CONNECTING || socket.readyState === WebSocket.OPEN) {
          socket.close(1000, 'Call ended')
        }
      }

      const pendingSessionId = sessionRef.current
      cleanupPromiseRef.current = (async () => {
        await endBackendSession(pendingSessionId)
        if (isMounted) setState(nextState)
      })()
      return cleanupPromiseRef.current
    }
    terminateRef.current = terminate

    const sendAudio = async (
      blob: Blob,
      mimeType: string,
      socket: WebSocket,
      turnId: number,
      recordingStartedAt: number,
      lastChunkAt: number,
    ) => {
      if (endingRef.current || submittedTurnsRef.current.has(turnId)) return
      submittedTurnsRef.current.add(turnId)
      if (blob.size < 512) {
        processingRef.current = false
        logVoiceEvent('empty_recording_not_submitted', turnId, { audioBytes: blob.size })
        showError('No audio was recorded. Hold Speak and try again.')
        setReadyWhenIdle()
        return
      }
      processingRef.current = true
      playbackStartedRef.current = false
      if (isMounted) setState('transcribing')
      try {
        const bytes = new Uint8Array(await blob.arrayBuffer())
        if (endingRef.current) return
        if (socket.readyState !== WebSocket.OPEN) {
          processingRef.current = false
          showError('The voice connection closed before the recording could be sent.')
          void terminate('error')
          return
        }
        let binary = ''
        for (let offset = 0; offset < bytes.length; offset += 0x8000) {
          binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000))
        }
        socket.send(JSON.stringify({
          type: 'audio',
          mime_type: mimeType,
          data: btoa(binary),
          turn_id: turnId,
        }))
        logVoiceEvent('audio_submitted', turnId, {
          audioBytes: bytes.length,
          recordingDurationMs: Math.max(0, lastChunkAt - recordingStartedAt),
        })
      } catch {
        processingRef.current = false
        recordingRequestedRef.current = false
        showError('The audio could not be sent. Please try speaking again.')
        setReadyWhenIdle()
      }
    }

    const startRecording = async () => {
      const socket = socketRef.current
      if (
        disposed
        || endingRef.current
        || recordingRequestedRef.current
        || processingRef.current
        || playingRef.current
        || recorderRef.current
      ) return
      if (!socket || socket.readyState !== WebSocket.OPEN) {
        showError('The voice connection is not ready. End the call and reconnect.')
        return
      }

      recordingRequestedRef.current = true
      playbackStartedRef.current = false
      if (isMounted) setState('requesting')
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true },
        })
        if (disposed || endingRef.current) {
          stopTracks(stream)
          recordingRequestedRef.current = false
          return
        }
        streamRef.current = stream
        const supportedMimeType = [
          'audio/webm;codecs=opus',
          'audio/webm',
          'audio/ogg;codecs=opus',
          'audio/mp4',
        ].find(type => MediaRecorder.isTypeSupported(type))
        const recorder = new MediaRecorder(stream, supportedMimeType ? { mimeType: supportedMimeType } : undefined)
        const chunks: Blob[] = []
        const turnId = ++turnIdRef.current
        const recordingStartedAt = Date.now()
        let firstChunkAt = 0
        let lastChunkAt = recordingStartedAt
        recorderRef.current = recorder
        recorder.ondataavailable = event => {
          if (!event.data.size) return
          chunks.push(event.data)
          lastChunkAt = Date.now()
          if (!firstChunkAt) {
            firstChunkAt = lastChunkAt
            logVoiceEvent('first_audio_chunk_captured', turnId, {
              elapsedSinceRecordingStartMs: firstChunkAt - recordingStartedAt,
            })
          }
        }
        recorder.onstop = () => {
          if (recorderRef.current === recorder) recorderRef.current = null
          stopRecordingRef.current = null
          releaseMicrophone(stream)
          if (disposed || endingRef.current) {
            recordingRequestedRef.current = false
            return
          }
          const blob = new Blob(chunks, { type: recorder.mimeType })
          logVoiceEvent('last_audio_chunk_captured', turnId, {
            audioBytes: blob.size,
            recordingDurationMs: Math.max(0, lastChunkAt - recordingStartedAt),
          })
          void sendAudio(blob, recorder.mimeType, socket, turnId, recordingStartedAt, lastChunkAt)
        }
        recorder.onerror = () => {
          if (recorderRef.current === recorder) recorderRef.current = null
          recorder.ondataavailable = null
          recorder.onstop = null
          recorder.onerror = null
          releaseMicrophone(stream)
          recordingRequestedRef.current = false
          processingRef.current = false
          showError('The microphone recording failed. Please try again.')
          setReadyWhenIdle()
        }
        recorder.start(250)
        stopRecordingRef.current = () => {
          if (recorder.state !== 'recording') return
          if (isMounted) setState('transcribing')
          try {
            recorder.stop()
          } catch {
            recorder.ondataavailable = null
            recorder.onstop = null
            recorder.onerror = null
            releaseMicrophone(stream)
            recorderRef.current = null
            recordingRequestedRef.current = false
            showError('The recording could not be stopped. Please try again.')
            setReadyWhenIdle()
          }
        }
        if (isMounted) setState('listening')
        logVoiceEvent('recording_started', turnId)
      } catch (micError) {
        recorderRef.current = null
        stopRecordingRef.current = null
        recordingRequestedRef.current = false
        const stream = streamRef.current
        streamRef.current = null
        stopTracks(stream)
        const denied = micError instanceof DOMException
          && (micError.name === 'NotAllowedError' || micError.name === 'SecurityError')
        showError(denied
          ? 'Microphone permission was denied. Allow microphone access and try again.'
          : 'The microphone could not be started. Check your device and try again.')
        if (isMounted && !endingRef.current) setState('ready')
      }
    }
    startRecordingRef.current = startRecording

    const start = async () => {
      try {
        const session = await api.createVoiceSession(); sessionRef.current = session.session_id
        if (disposed || endingRef.current) {
          await endBackendSession(session.session_id)
          return
        }
        const socket = new WebSocket(websocketUrl(`/ws/voice/${session.session_id}`))
        socketRef.current = socket
        socket.onopen = async () => {
          if (disposed || endingRef.current) {
            socket.close(1000, 'Call ended')
            return
          }
          processingRef.current = true
          setState('thinking')
          durationTimerRef.current = window.setInterval(() => setDuration(d => d + 1), 1000)
        }
        socket.onmessage = async event => {
          if (disposed || endingRef.current) return
          let message: { type?: string; text?: string; timestamp?: string; audio?: string; greeting?: boolean }
          try { message = JSON.parse(event.data) }
          catch {
            showError('Received an unreadable response from the voice service.')
            void terminate('error')
            return
          }
          if (message.type && ['caller', 'assistant', 'system'].includes(message.type)) {
            setTranscript(prev => [...prev, {
              role: message.type === 'caller' ? 'caller' : message.type === 'assistant' ? 'assistant' : 'system',
              text: message.text ?? '',
              timestamp: message.timestamp || new Date().toISOString(),
            }])
            if (message.type === 'caller') setState('thinking')
            if (message.type === 'assistant') {
              setError('')
              reportedErrorsRef.current.clear()
            }
          }
          if (message.type === 'greeting_started') {
            processingRef.current = true
            playbackStartedRef.current = false
            setState('thinking')
          }
          if (message.type === 'error') showError(message.text ?? 'The voice service could not process the audio.')
          if (message.type === 'turn_complete') {
            processingRef.current = false
            setReadyWhenIdle()
          }
          if (message.type === 'tts' && message.audio) {
            if (message.greeting && greetingAudioHandledRef.current) return
            if (message.greeting) greetingAudioHandledRef.current = true
            if (playbackStartedRef.current) return
            playbackStartedRef.current = true
            const audio = new Audio(`data:audio/mpeg;base64,${message.audio}`)
            audioRef.current = audio
            playingRef.current = true
            audio.onplay = () => {
              if (!endingRef.current && isMounted) setState('speaking')
              logVoiceEvent('playback_started', turnIdRef.current)
            }
            audio.onended = () => {
              if (audioRef.current === audio) audioRef.current = null
              playingRef.current = false
              logVoiceEvent('playback_ended', turnIdRef.current)
              setReadyWhenIdle()
            }
            audio.onerror = () => {
              if (audioRef.current === audio) audioRef.current = null
              playingRef.current = false
              logVoiceEvent('playback_failed', turnIdRef.current)
              showError('Audio playback was blocked by the browser.')
              setReadyWhenIdle()
            }
            audio.play().catch(() => {
              playingRef.current = false
              logVoiceEvent('playback_failed', turnIdRef.current)
              showError('Audio playback was blocked by the browser.')
              setReadyWhenIdle()
            })
          }
        }
        socket.onerror = () => {
          if (disposed || endingRef.current) return
          showError('The voice connection failed.')
          void terminate('error')
        }
        socket.onclose = () => {
          if (disposed || endingRef.current) return
          showError('The voice connection was interrupted.')
          void terminate('error')
        }
      } catch (err) {
        if (disposed || endingRef.current) return
        showError(err instanceof Error ? err.message : 'Could not start the voice session.')
        void terminate('error')
      }
    }

    const onPageHide = () => { void terminate('ended') }
    window.addEventListener('pagehide', onPageHide)
    queueMicrotask(() => { if (!disposed) void start() })
    return () => {
      disposed = true
      isMounted = false
      window.removeEventListener('pagehide', onPageHide)
      void terminate('ended')
    }
  }, [])
  const endCall = () => { void terminateRef.current?.('ended') }
  const canRecord = state === 'ready' || state === 'listening'
  const statusText = ({
    connecting: 'Connecting…',
    ready: 'Ready',
    requesting: 'Requesting microphone…',
    listening: 'Listening…',
    transcribing: 'Transcribing…',
    thinking: 'Thinking…',
    speaking: 'Speaking…',
    ending: 'Ending call…',
    ended: 'Call ended',
    error: 'Connection error',
  } as const)[state]
  const minutes = Math.floor(duration / 60).toString().padStart(2, '0'); const seconds = (duration % 60).toString().padStart(2, '0')
  return <motion.div className="call-backdrop" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}><motion.div className="call-modal" initial={{ y: 16, scale: .98 }} animate={{ y: 0, scale: 1 }}>
    <button className="call-close" onClick={onClose} aria-label="Close call"><X size={18} /></button><div className="call-header"><div className="call-avatar"><Stethoscope size={30} /></div><div><h2>VoxCare Assistant</h2><p role="status" aria-live="polite">{statusText}</p></div><time>{minutes}:{seconds}</time></div>
    {error && <div className="call-error" role="alert">{error}</div>}<div className={`waveform${state === 'listening' ? ' recording' : ''}`} aria-hidden="true">{[1,2,3,4,5,6,7,8,9,10,11,12].map(i => <span key={i} style={{ animationDelay: `${i * 70}ms` }} />)}</div>
    <div className="transcript" aria-live="polite">{transcript.map((item, index) => <div className={`message ${item.role}`} key={`${item.timestamp}-${index}`}><span>{item.role === 'caller' ? 'You' : item.role === 'assistant' ? 'VoxCare' : 'System'}</span><p>{item.text}</p></div>)}<div ref={transcriptEndRef} /></div>
    <div className="call-controls"><button type="button" className={`speak-button${state === 'listening' ? ' stop' : ''}`} onClick={() => state === 'listening' ? stopRecordingRef.current?.() : void startRecordingRef.current?.()} disabled={!canRecord} aria-label={state === 'listening' ? 'Stop' : state === 'requesting' ? 'Requesting microphone' : 'Speak'}>{state === 'listening' ? <Square size={19} /> : <Mic size={20} />}<span>{state === 'listening' ? 'Stop' : state === 'requesting' ? 'Requesting…' : 'Speak'}</span></button><button className="end-call" onClick={endCall} disabled={state === 'ending' || state === 'ended'}><PhoneOff size={22} /><span>{state === 'ending' ? 'Ending…' : 'End call'}</span></button></div>
  </motion.div></motion.div>
}

export default function App() {
  return <QueryClientProvider client={queryClient}><BrowserRouter><Layout><Routes><Route path="/" element={<Overview />} /><Route path="/doctors" element={<DoctorsPage />} /><Route path="/appointments" element={<AppointmentsPage />} /><Route path="/settings" element={<SettingsPage />} /></Routes></Layout></BrowserRouter></QueryClientProvider>
}
