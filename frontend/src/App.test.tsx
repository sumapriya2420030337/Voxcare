import { afterEach, describe, expect, it, vi } from 'vitest'
import { StrictMode } from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import App from './App'

const doctor = {
  id: 1,
  name: 'Dr. Ananya Rao',
  specialty: 'Cardiology',
  qualification: 'MBBS, MD - Cardiology',
  experience: '12 years',
  consultation_duration: 30,
  active: true,
}

const slot = {
  slot_id: 14,
  doctor_id: 1,
  doctor_name: doctor.name,
  specialty: doctor.specialty,
  consultation_duration: 30,
  appointment_date: '2026-11-27',
  start_time: '09:00',
  end_time: '09:30',
  status: 'available',
}

const greeting = "Hello! Welcome to VoxCare. I'm your virtual healthcare assistant. I can help you book, manage, or cancel doctor appointments. How can I help you today?"

type MockAppointment = {
  id: number
  doctor_id: number
  doctor_name: string
  specialty: string
  consultation_duration: number
  patient_name: string
  caller_phone: string
  consultation_reason: string
  appointment_date: string
  start_time: string
  end_time: string
  status: 'Confirmed' | 'Cancelled' | 'Completed'
  can_cancel: boolean
  created_at: string
}

class MockMediaRecorder {
  static instances: MockMediaRecorder[] = []
  static events: string[] = []
  static isTypeSupported = vi.fn(() => true)
  state: RecordingState = 'inactive'
  mimeType: string
  ondataavailable: ((event: BlobEvent) => void) | null = null
  onstop: ((event: Event) => void) | null = null
  onerror: ((event: Event) => void) | null = null
  stopCount = 0
  finalChunkSize = 1024

  constructor(_stream: MediaStream, options?: MediaRecorderOptions) {
    this.mimeType = options?.mimeType ?? 'audio/webm'
    MockMediaRecorder.instances.push(this)
  }

  start(_timeslice?: number) {
    this.state = 'recording'
  }

  emitChunk(size = 1024) {
    if (this.state !== 'recording' && size !== this.finalChunkSize) return
    if (!size) return
    MockMediaRecorder.events.push('dataavailable')
    this.ondataavailable?.({
      data: new Blob([new Uint8Array(size)], { type: this.mimeType }),
    } as BlobEvent)
  }

  stop() {
    if (this.state === 'inactive') return
    this.stopCount += 1
    this.state = 'inactive'
    queueMicrotask(() => {
      this.emitChunk(this.finalChunkSize)
      MockMediaRecorder.events.push('stop')
      this.onstop?.(new Event('stop'))
    })
  }
}

class MockAudio {
  static instances: MockAudio[] = []
  static autoEnd = true
  onplay: (() => void) | null = null
  onended: (() => void) | null = null
  onerror: (() => void) | null = null

  constructor(_source: string) {
    MockAudio.instances.push(this)
  }

  play = vi.fn(async () => {
    this.onplay?.()
    if (MockAudio.autoEnd) queueMicrotask(() => this.finish())
  })

  finish() { this.onended?.() }
  pause() {}
  removeAttribute() {}
  load() {}
}

function installBrowserMocks() {
  let appointments: MockAppointment[] = []
  let sessionCount = 0
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input))
    const method = init?.method ?? 'GET'
    let data: unknown = {}
    let status = 200

    if (url.pathname === '/api/health') data = { status: 'healthy' }
    else if (url.pathname === '/api/clinic/time') data = { date: '2026-11-27', time: '10:00', timezone: 'local' }
    else if (url.pathname === '/api/doctors') data = [doctor]
    else if (url.pathname === '/api/doctors/1/availability') data = [slot]
    else if (url.pathname === '/api/appointments' && method === 'POST') {
      const body = JSON.parse(String(init?.body))
      const appointment: MockAppointment = {
        id: 42,
        doctor_id: doctor.id,
        doctor_name: doctor.name,
        specialty: doctor.specialty,
        consultation_duration: doctor.consultation_duration,
        patient_name: body.patient_name,
        caller_phone: '***-***-3210',
        consultation_reason: body.consultation_reason,
        appointment_date: body.appointment_date,
        start_time: body.start_time,
        end_time: '09:30',
        status: 'Confirmed',
        can_cancel: true,
        created_at: new Date().toISOString(),
      }
      appointments = [appointment]
      data = appointment
      status = 201
    } else if (url.pathname === '/api/appointments') data = appointments
    else if (url.pathname === '/api/dashboard/stats') data = { total_doctors: 1, todays_appointments: appointments.length, available_slots: 10, completed_appointments: 0 }
    else if (url.pathname === '/api/activity') data = []
    else if (url.pathname === '/api/settings/status') data = { backend: 'online', database: 'connected', groq: 'configured', stt: 'configured', tts: 'configured' }
    else if (url.pathname === '/api/voice/sessions' && method === 'POST') data = { session_id: `test-session-${++sessionCount}` }
    else if (url.pathname.endsWith('/end')) data = { status: 'ended' }
    else { data = { detail: 'Not found' }; status = 404 }

    return {
      ok: status >= 200 && status < 300,
      status,
      json: async () => data,
    } as Response
  })

  class MockWebSocket {
    static OPEN = 1
    static CONNECTING = 0
    static instances: MockWebSocket[] = []
    static respondToAudio = true
    static failGreetingTts = false
    readyState = 0
    url: string
    closeCount = 0
    sent: string[] = []
    received: Array<{ type: string; text?: string; audio?: string; greeting?: boolean }> = []
    onopen: ((event: Event) => void) | null = null
    onmessage: ((event: MessageEvent) => void) | null = null
    onerror: ((event: Event) => void) | null = null
    onclose: ((event: CloseEvent) => void) | null = null

    constructor(url: string) {
      this.url = url
      MockWebSocket.instances.push(this)
      queueMicrotask(() => {
        this.readyState = MockWebSocket.OPEN
        this.onopen?.(new Event('open'))
        if (!this.url.endsWith('/dashboard-sync')) {
          this.deliver({ type: 'system', text: 'Secure voice session connected.' })
          this.deliver({ type: 'greeting_started' })
          this.deliver({ type: 'assistant', text: greeting })
          if (MockWebSocket.failGreetingTts) {
            this.deliver({ type: 'error', text: 'The greeting is available as text, but audio playback could not be prepared.' })
          } else {
            this.deliver({ type: 'tts', audio: 'AQID', greeting: true })
          }
          this.deliver({ type: 'turn_complete' })
        }
      })
    }

    send(value: string) {
      this.sent.push(value)
      const message = JSON.parse(value)
      if (message.type === 'caller_transcript') {
        queueMicrotask(() => {
          this.deliver({ type: 'caller', text: message.text })
          this.deliver({ type: 'assistant', text: 'I can check actual availability for you.' })
        })
      } else if (message.type === 'audio') {
        MockMediaRecorder.events.push('websocket_audio_sent')
        if (!MockWebSocket.respondToAudio) return
        queueMicrotask(() => {
          this.deliver({ type: 'caller', text: `Recognized turn ${message.turn_id}` })
          this.deliver({ type: 'assistant', text: `Assistant response ${message.turn_id}` })
          this.deliver({ type: 'tts', audio: 'AQID' })
          this.deliver({ type: 'turn_complete' })
        })
      }
    }

    deliver(message: { type: string; text?: string; audio?: string; greeting?: boolean }) {
      this.received.push(message)
      this.onmessage?.({ data: JSON.stringify(message) } as MessageEvent)
    }

    close() {
      this.closeCount += 1
      this.readyState = 3
      this.onclose?.(new CloseEvent('close'))
    }
  }

  MockWebSocket.instances = []
  MockWebSocket.respondToAudio = true
  MockWebSocket.failGreetingTts = false
  MockMediaRecorder.events = []
  MockAudio.instances = []
  MockAudio.autoEnd = true
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal('WebSocket', MockWebSocket)
  vi.stubGlobal('Audio', MockAudio)
  return {
    fetchMock,
    webSockets: MockWebSocket.instances,
    mockWebSocket: MockWebSocket,
    audioMocks: {
      instances: () => MockAudio.instances,
      setAutoEnd: (autoEnd: boolean) => { MockAudio.autoEnd = autoEnd },
    },
  }
}

function installMicrophoneMock(denied = false) {
  const originalDescriptor = Object.getOwnPropertyDescriptor(navigator, 'mediaDevices')
  const track = { stop: vi.fn(), enabled: true }
  const stream = {
    getTracks: () => [track],
    getAudioTracks: () => [track],
  } as unknown as MediaStream
  const getUserMedia = vi.fn(denied
    ? async () => { throw new DOMException('Permission denied', 'NotAllowedError') }
    : async () => stream)
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: { getUserMedia },
  })
  MockMediaRecorder.instances = []
  MockMediaRecorder.events = []
  vi.stubGlobal('MediaRecorder', MockMediaRecorder)
  return {
    getUserMedia,
    track,
    restore: () => {
      if (originalDescriptor) Object.defineProperty(navigator, 'mediaDevices', originalDescriptor)
      else Reflect.deleteProperty(navigator, 'mediaDevices')
    },
  }
}

let restoreMicrophoneMock: (() => void) | undefined
let restoreScrollIntoView: (() => void) | undefined

afterEach(() => {
  cleanup()
  restoreMicrophoneMock?.()
  restoreMicrophoneMock = undefined
  restoreScrollIntoView?.()
  restoreScrollIntoView = undefined
  window.history.pushState({}, '', '/')
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const waitForVoiceState = (expected: string) => waitFor(() => {
  expect(document.querySelector('.call-header [role="status"]')?.textContent).toBe(expected)
})

describe('VoxCare appointment and chat flows', () => {
  it('validates, reviews, confirms, and persists the complete manual booking form', async () => {
    const { fetchMock } = installBrowserMocks()
    render(<App />)

    fireEvent.click(screen.getByRole('link', { name: 'Doctors' }))
    fireEvent.click(await screen.findByRole('button', { name: 'View slots' }))
    fireEvent.click(await screen.findByRole('button', { name: /9:00 am available/i }))

    fireEvent.click(screen.getByRole('button', { name: 'Review booking' }))
    expect(await screen.findByText('Enter the patient’s full name.')).toBeTruthy()
    expect(fetchMock.mock.calls.some(([input, init]) => new URL(String(input)).pathname === '/api/appointments' && init?.method === 'POST')).toBe(false)

    fireEvent.change(screen.getByLabelText('Patient full name'), { target: { value: 'Jamie Example' } })
    fireEvent.change(screen.getByLabelText('Patient phone number'), { target: { value: '5550103210' } })
    fireEvent.change(screen.getByLabelText('Reason for consultation'), { target: { value: 'Routine cardiology follow-up' } })
    fireEvent.click(screen.getByRole('button', { name: 'Review booking' }))
    expect(await screen.findByRole('heading', { name: 'Review your appointment' })).toBeTruthy()
    expect(screen.getByText(/Reason: Routine cardiology follow-up/)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Edit details' }))
    expect((screen.getByLabelText('Patient full name') as HTMLInputElement).value).toBe('Jamie Example')
    fireEvent.click(screen.getByRole('button', { name: 'Review booking' }))
    fireEvent.click(screen.getByRole('button', { name: 'Confirm appointment' }))

    expect(await screen.findByRole('heading', { name: 'Appointment confirmed' })).toBeTruthy()
    expect(screen.getByText('Confirmation #42')).toBeTruthy()
    const createCall = fetchMock.mock.calls.find(([input, init]) => new URL(String(input)).pathname === '/api/appointments' && init?.method === 'POST')
    expect(createCall).toBeTruthy()
    expect(JSON.parse(String(createCall?.[1]?.body))).toMatchObject({
      patient_name: 'Jamie Example',
      caller_phone: '5550103210',
      consultation_reason: 'Routine cardiology follow-up',
      confirmed: true,
    })
  })

  it('sends non-empty chat messages and renders the assistant response in order', async () => {
    installBrowserMocks()
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'Chat with AI' }))

    const input = await screen.findByLabelText('Message the AI assistant')
    expect((screen.getByRole('button', { name: 'Send message' }) as HTMLButtonElement).disabled).toBe(true)
    fireEvent.change(input, { target: { value: 'I need a cardiologist' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }))

    const callerMessage = await screen.findByText('I need a cardiologist')
    const assistantMessage = await screen.findByText('I can check actual availability for you.')
    await waitFor(() => {
      expect(callerMessage.compareDocumentPosition(assistantMessage) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    })
    expect((screen.getByRole('button', { name: 'Send message' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('cleans up microphone, recorder, socket, and backend session on repeated End Call clicks', async () => {
    const { fetchMock, webSockets } = installBrowserMocks()
    const microphone = installMicrophoneMock()
    restoreMicrophoneMock = microphone.restore
    render(<StrictMode><App /></StrictMode>)

    fireEvent.click(screen.getByRole('button', { name: 'Try a Call' }))
    expect(await screen.findByText('Secure voice session connected.')).toBeTruthy()
    await waitForVoiceState('Ready')
    fireEvent.click(screen.getByRole('button', { name: 'Speak' }))
    await waitForVoiceState('Listening…')
    const recorder = MockMediaRecorder.instances[0]
    expect(recorder.state).toBe('recording')
    const callSocket = webSockets.find(socket => socket.url.includes('/ws/voice/') && !socket.url.endsWith('/dashboard-sync'))
    expect(callSocket).toBeTruthy()
    const lateMessageHandler = callSocket?.onmessage
    expect(fetchMock.mock.calls.filter(([input, init]) =>
      new URL(String(input)).pathname === '/api/voice/sessions' && init?.method === 'POST',
    )).toHaveLength(1)

    fireEvent.click(screen.getByRole('button', { name: 'End call' }))
    await screen.findByText('Call ended')
    fireEvent.click(screen.getByRole('button', { name: 'End call' }))
    lateMessageHandler?.({ data: JSON.stringify({ type: 'assistant', text: 'Late response' }) } as MessageEvent)

    expect(microphone.track.stop).toHaveBeenCalledTimes(1)
    expect(recorder.stopCount).toBe(1)
    expect(callSocket?.closeCount).toBe(1)
    expect(callSocket?.sent).toHaveLength(0)
    expect(screen.queryByText('Late response')).toBeNull()
    expect(fetchMock.mock.calls.filter(([input]) => new URL(String(input)).pathname.endsWith('/end'))).toHaveLength(1)
  })

  it('handles microphone permission denial and allows the call to be ended', async () => {
    const { fetchMock, webSockets } = installBrowserMocks()
    const microphone = installMicrophoneMock(true)
    restoreMicrophoneMock = microphone.restore
    render(<App />)

    fireEvent.click(screen.getByRole('button', { name: 'Try a Call' }))
    expect(await screen.findByText('Secure voice session connected.')).toBeTruthy()
    await waitForVoiceState('Ready')
    expect(microphone.getUserMedia).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Speak' }))
    await screen.findByRole('alert')

    expect(document.querySelector('.call-error')?.textContent).toContain('Microphone permission was denied')
    await waitForVoiceState('Ready')
    expect(MockMediaRecorder.instances).toHaveLength(0)
    expect(fetchMock.mock.calls.some(([input]) => new URL(String(input)).pathname.endsWith('/end'))).toBe(false)
    expect(webSockets.find(socket => socket.url.includes('/ws/voice/') && !socket.url.endsWith('/dashboard-sync'))?.closeCount).toBe(0)
    fireEvent.click(screen.getByRole('button', { name: 'End call' }))
    await screen.findByText('Call ended')
  })

  it('submits one complete recording including the final chunk and supports a second interaction', async () => {
    const { webSockets } = installBrowserMocks()
    const microphone = installMicrophoneMock()
    restoreMicrophoneMock = microphone.restore
    render(<App />)

    fireEvent.click(screen.getByRole('button', { name: 'Try a Call' }))
    expect(await screen.findByText('Secure voice session connected.')).toBeTruthy()
    await waitForVoiceState('Ready')
    expect(microphone.getUserMedia).not.toHaveBeenCalled()
    const callSocket = webSockets.find(socket =>
      socket.url.includes('/ws/voice/') && !socket.url.endsWith('/dashboard-sync'),
    )
    expect(callSocket).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Speak' }))
    await waitForVoiceState('Listening…')
    const firstRecorder = MockMediaRecorder.instances[0]
    firstRecorder.emitChunk(256)
    firstRecorder.finalChunkSize = 768
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    await screen.findByText('Recognized turn 1')
    await screen.findByText('Assistant response 1')
    await waitForVoiceState('Ready')

    const firstAudioMessages = callSocket?.sent
      .filter(item => JSON.parse(item).type === 'audio')
      .map(item => JSON.parse(item))
    expect(firstAudioMessages).toHaveLength(1)
    expect(firstAudioMessages?.[0].turn_id).toBe(1)
    expect(atob(firstAudioMessages?.[0].data ?? '').length).toBe(1024)
    expect(MockMediaRecorder.events.slice(-3)).toEqual([
      'dataavailable',
      'stop',
      'websocket_audio_sent',
    ])

    fireEvent.click(screen.getByRole('button', { name: 'Speak' }))
    await waitForVoiceState('Listening…')
    const secondRecorder = MockMediaRecorder.instances[1]
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    await screen.findByText('Recognized turn 2')
    await screen.findByText('Assistant response 2')
    await waitForVoiceState('Ready')

    const audioMessages = callSocket?.sent
      .filter(item => JSON.parse(item).type === 'audio')
      .map(item => JSON.parse(item))
    const deliveredTypes = callSocket?.received.map(message => message.type)

    expect(audioMessages).toHaveLength(2)
    expect(audioMessages?.map(message => message.turn_id)).toEqual([1, 2])
    expect(secondRecorder.stopCount).toBe(1)
    expect(microphone.getUserMedia).toHaveBeenCalledTimes(2)
    expect(deliveredTypes?.filter(type => type === 'caller')).toHaveLength(2)
    expect(deliveredTypes?.filter(type => type === 'assistant')).toHaveLength(3)
    expect(deliveredTypes?.filter(type => type === 'tts')).toHaveLength(3)
    expect(deliveredTypes?.filter(type => type === 'turn_complete')).toHaveLength(3)

    fireEvent.click(screen.getByRole('button', { name: 'End call' }))
    await screen.findByText('Call ended')
  })

  it('does not send an empty recording to the backend', async () => {
    const { webSockets } = installBrowserMocks()
    const microphone = installMicrophoneMock()
    restoreMicrophoneMock = microphone.restore
    render(<App />)

    fireEvent.click(screen.getByRole('button', { name: 'Try a Call' }))
    await waitForVoiceState('Ready')
    fireEvent.click(screen.getByRole('button', { name: 'Speak' }))
    await waitForVoiceState('Listening…')
    MockMediaRecorder.instances[0].finalChunkSize = 0
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))

    await screen.findByRole('alert')
    expect(document.querySelector('.call-error')?.textContent).toContain('No audio was recorded')
    await waitForVoiceState('Ready')
    const callSocket = webSockets.find(socket => socket.url.includes('/ws/voice/') && !socket.url.endsWith('/dashboard-sync'))
    expect(callSocket?.sent.filter(item => JSON.parse(item).type === 'audio')).toHaveLength(0)
    expect(callSocket?.received.filter(message => message.type === 'caller')).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'End call' }))
    await screen.findByText('Call ended')
  })

  it('disables Speak while processing and playing assistant audio', async () => {
    const { webSockets, mockWebSocket, audioMocks } = installBrowserMocks()
    mockWebSocket.respondToAudio = false
    const microphone = installMicrophoneMock()
    restoreMicrophoneMock = microphone.restore
    render(<App />)

    fireEvent.click(screen.getByRole('button', { name: 'Try a Call' }))
    await waitForVoiceState('Ready')
    audioMocks.setAutoEnd(false)
    fireEvent.click(screen.getByRole('button', { name: 'Speak' }))
    await waitForVoiceState('Listening…')
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    await waitForVoiceState('Transcribing…')
    const speakButton = screen.getByRole('button', { name: 'Speak' }) as HTMLButtonElement
    expect(speakButton.disabled).toBe(true)

    const callSocket = webSockets.find(socket => socket.url.includes('/ws/voice/') && !socket.url.endsWith('/dashboard-sync'))
    callSocket?.deliver({ type: 'caller', text: 'Recognized test utterance' })
    await waitForVoiceState('Thinking…')
    callSocket?.deliver({ type: 'assistant', text: 'Assistant test reply' })
    callSocket?.deliver({ type: 'tts', audio: 'AQID' })
    await waitForVoiceState('Speaking…')
    callSocket?.deliver({ type: 'turn_complete' })
    expect(speakButton.disabled).toBe(true)

    audioMocks.instances().slice(-1)[0].finish()
    await waitForVoiceState('Ready')
    expect((screen.getByRole('button', { name: 'Speak' }) as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'End call' }))
    await screen.findByText('Call ended')
  })

  it('starts a fresh voice session after the previous call ended', async () => {
    const { fetchMock, webSockets, audioMocks } = installBrowserMocks()
    const microphone = installMicrophoneMock()
    restoreMicrophoneMock = microphone.restore
    render(<App />)

    fireEvent.click(screen.getByRole('button', { name: 'Try a Call' }))
    expect(await screen.findByText('Secure voice session connected.')).toBeTruthy()
    expect(await screen.findByText(greeting)).toBeTruthy()
    await waitForVoiceState('Ready')
    expect(audioMocks.instances()).toHaveLength(1)
    const firstCallSocket = webSockets.find(socket => socket.url.includes('/ws/voice/') && !socket.url.endsWith('/dashboard-sync'))
    expect(firstCallSocket?.received.filter(message => message.greeting)).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'End call' }))
    await screen.findByText('Call ended')
    fireEvent.click(screen.getByRole('button', { name: 'Close call' }))

    await waitFor(() => expect(document.querySelector('.call-modal')).toBeNull(), { timeout: 3000 })
    fireEvent.click(screen.getByRole('button', { name: 'Try a Call' }))
    expect(await screen.findByText(greeting)).toBeTruthy()
    await waitForVoiceState('Ready')
    await waitFor(() => expect(fetchMock.mock.calls.filter(([input, init]) =>
      new URL(String(input)).pathname === '/api/voice/sessions' && init?.method === 'POST',
    )).toHaveLength(2))
    const callSockets = webSockets.filter(socket => socket.url.includes('/ws/voice/') && !socket.url.endsWith('/dashboard-sync'))
    await waitFor(() => expect(callSockets).toHaveLength(2))

    expect(callSockets[0].closeCount).toBe(1)
    expect(callSockets[1].readyState).toBe(1)
    expect(audioMocks.instances()).toHaveLength(2)
    expect(callSockets[1].received.filter(message => message.greeting)).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'End call' }))
    await screen.findByText('Call ended')
  })

  it('keeps the greeting text and enables Speak when greeting TTS fails', async () => {
    const { mockWebSocket } = installBrowserMocks()
    mockWebSocket.failGreetingTts = true
    render(<App />)

    fireEvent.click(screen.getByRole('button', { name: 'Try a Call' }))
    expect(await screen.findByText(greeting)).toBeTruthy()
    await waitForVoiceState('Ready')
    expect(screen.getByRole('alert').textContent).toContain('greeting is available as text')
    expect((screen.getByRole('button', { name: 'Speak' }) as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'End call' }))
    await screen.findByText('Call ended')
  })

  it('keeps long assistant messages readable and scrolls new messages into view', async () => {
    const { webSockets } = installBrowserMocks()
    const scrollIntoView = vi.fn()
    const originalDescriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollIntoView')
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
      configurable: true,
      value: scrollIntoView,
    })
    restoreScrollIntoView = () => {
      if (originalDescriptor) Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', originalDescriptor)
      else Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView')
    }
    render(<App />)

    fireEvent.click(screen.getByRole('button', { name: 'Try a Call' }))
    await waitForVoiceState('Ready')
    const longPrompt = 'Please confirm your complete phone number:\n1234567891.\nIs this correct?'
    const callSocket = webSockets.find(socket => socket.url.includes('/ws/voice/') && !socket.url.endsWith('/dashboard-sync'))
    callSocket?.deliver({ type: 'assistant', text: longPrompt })

    await waitFor(() => {
      const paragraphs = Array.from(document.querySelectorAll('.message.assistant p'))
      expect(paragraphs.some(paragraph => paragraph.textContent === longPrompt)).toBe(true)
    })
    const messageParagraph = Array.from(document.querySelectorAll('.message.assistant p'))
      .find(paragraph => paragraph.textContent === longPrompt)
    await waitFor(() => expect(scrollIntoView).toHaveBeenCalled())
    expect(messageParagraph?.textContent).toBe(longPrompt)
    expect(messageParagraph?.closest('.message')?.className).toContain('assistant')
    fireEvent.click(screen.getByRole('button', { name: 'End call' }))
    await screen.findByText('Call ended')
  })
})
