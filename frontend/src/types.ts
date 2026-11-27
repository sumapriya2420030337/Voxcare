export type Doctor = {
  id: number
  name: string
  specialty: string
  qualification: string
  experience: string
  consultation_duration: number
  active: boolean
}

export type Appointment = {
  id: number
  doctor_id: number
  doctor_name: string
  specialty: string
  consultation_duration: number
  patient_name: string | null
  caller_phone: string
  consultation_reason: string | null
  appointment_date: string
  start_time: string
  end_time: string
  status: 'Confirmed' | 'Cancelled' | 'Completed'
  can_cancel: boolean
  created_at: string
}

export type Slot = {
  slot_id: number
  doctor_id: number
  doctor_name: string
  specialty: string
  consultation_duration: number
  appointment_date: string
  start_time: string
  end_time: string
  status: 'available' | 'booked'
}

export type Activity = {
  id: number
  event_type: string
  description: string
  created_at: string
}
