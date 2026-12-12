import type { RoomKind } from "@/lib/types";

// Fictional people and placeholder numbers only (UI brief M3-M5).
// Each simulated elder carries one planted case from REQUIREMENTS.md SIM-1,
// so every status badge and every visit signal has something to show.

export type PlantedCase =
  | "emergency" // escalated incident in progress, calls placed
  | "asking" // incident in progress, phone checking for movement
  | "nobody_reached" // escalated, no call connected
  | "sensor_offline" // one radar silent for 2 h
  | "inactive" // no movement anywhere for 5 h today
  | "declining" // little movement in the house over the last days
  | "restless_nights" // bedroom movement in the deep night
  | "night_bathroom" // more night bathroom trips
  | "false_alarms" // several "not a fall" detections this week
  | "overdue" // routine visit overdue
  | "accepted_visit"; // an agent suggestion already accepted by staff

export interface ElderSeed {
  id: string;
  name: string;
  age: number;
  simulated: boolean;
  houseNo: number;
  district: string;
  notes: string;
  rooms: RoomKind[];
  family: { name: string; relation: string };
  cases: PlantedCase[];
  lastVisitDaysAgo: number;
  wake: number; // hour
  sleep: number; // hour
  activity: number; // 1 = average
  incidentRate: number; // detections per day
}

export const ALL_ROOMS: RoomKind[] = ["bedroom", "bathroom", "kitchen", "living_room"];

export const HOSPITAL_LINE = { name: "Hospital line", relation: "Hospital", phone: "+886 900 000 199" } as const;

export const STAFF = ["Amy Chen", "Jason Lee", "Grace Wu"] as const;

export const ELDER_SEEDS: ElderSeed[] = [
  {
    id: "e-00",
    name: "Lin Mei-ling",
    age: 78,
    simulated: false,
    houseNo: 12,
    district: "East",
    notes: "Lives alone. Uses a walker at night. The radar is in the bedroom.",
    rooms: ["bedroom"],
    family: { name: "Lin Hui-wen", relation: "Daughter" },
    cases: [],
    lastVisitDaysAgo: 12,
    wake: 6,
    sleep: 22,
    activity: 1,
    incidentRate: 0.07,
  },
  { id: "e-01", name: "Chen Wei-ming", age: 82, simulated: true, houseNo: 28, district: "North", notes: "Diabetic. Morning walks.", rooms: ALL_ROOMS, family: { name: "Chen Yu-ting", relation: "Daughter" }, cases: [], lastVisitDaysAgo: 9, wake: 6, sleep: 22, activity: 1.1, incidentRate: 0.1 },
  { id: "e-02", name: "Huang Shu-fen", age: 85, simulated: true, houseNo: 7, district: "East", notes: "Hip replacement in 2024.", rooms: ALL_ROOMS, family: { name: "Huang Chien-ming", relation: "Son" }, cases: ["emergency"], lastVisitDaysAgo: 18, wake: 7, sleep: 22, activity: 0.9, incidentRate: 0.12 },
  { id: "e-03", name: "Chang Chih-hao", age: 79, simulated: true, houseNo: 41, district: "Xiangshan", notes: "Lives alone since 2025.", rooms: ALL_ROOMS, family: { name: "Chang Ya-wen", relation: "Daughter" }, cases: ["declining"], lastVisitDaysAgo: 14, wake: 6, sleep: 23, activity: 1, incidentRate: 0.1 },
  { id: "e-04", name: "Kao Li-hua", age: 74, simulated: true, houseNo: 3, district: "North", notes: "Hearing aid in the left ear.", rooms: ALL_ROOMS, family: { name: "Kao Ming-hsun", relation: "Son" }, cases: ["asking"], lastVisitDaysAgo: 6, wake: 7, sleep: 23, activity: 1.15, incidentRate: 0.1 },
  { id: "e-05", name: "Li Ya-ting", age: 88, simulated: true, houseNo: 56, district: "East", notes: "Mild memory problems.", rooms: ALL_ROOMS, family: { name: "Li Pei-shan", relation: "Niece" }, cases: ["restless_nights"], lastVisitDaysAgo: 16, wake: 6, sleep: 21, activity: 0.85, incidentRate: 0.12 },
  { id: "e-06", name: "Wang Kuo-hua", age: 91, simulated: true, houseNo: 19, district: "Xiangshan", notes: "Walks with a cane.", rooms: ALL_ROOMS, family: { name: "Wang Shu-hui", relation: "Daughter" }, cases: ["accepted_visit"], lastVisitDaysAgo: 22, wake: 7, sleep: 21, activity: 0.8, incidentRate: 0.14 },
  { id: "e-07", name: "Wu Hsiu-lan", age: 83, simulated: true, houseNo: 64, district: "North", notes: "Takes a diuretic in the evening.", rooms: ALL_ROOMS, family: { name: "Wu Chia-hao", relation: "Son" }, cases: ["night_bathroom"], lastVisitDaysAgo: 11, wake: 6, sleep: 22, activity: 0.95, incidentRate: 0.1 },
  { id: "e-08", name: "Liu Chun-mei", age: 77, simulated: true, houseNo: 9, district: "East", notes: "Active, gardens every morning.", rooms: ALL_ROOMS, family: { name: "Liu Kai-wen", relation: "Son" }, cases: [], lastVisitDaysAgo: 4, wake: 6, sleep: 22, activity: 1.2, incidentRate: 0.08 },
  { id: "e-09", name: "Tsai Ming-te", age: 86, simulated: true, houseNo: 33, district: "Xiangshan", notes: "Heart condition. Naps after lunch.", rooms: ALL_ROOMS, family: { name: "Tsai Hsin-yi", relation: "Daughter" }, cases: ["inactive"], lastVisitDaysAgo: 8, wake: 7, sleep: 22, activity: 0.9, incidentRate: 0.1 },
  { id: "e-10", name: "Yang Li-chu", age: 80, simulated: true, houseNo: 15, district: "North", notes: "Uses a walker.", rooms: ALL_ROOMS, family: { name: "Yang Tsung-han", relation: "Son" }, cases: [], lastVisitDaysAgo: 19, wake: 6, sleep: 22, activity: 1, incidentRate: 0.1 },
  { id: "e-11", name: "Hsu Wen-hsiung", age: 76, simulated: true, houseNo: 72, district: "East", notes: "Sits down heavily (sensor sees fast movements).", rooms: ALL_ROOMS, family: { name: "Hsu Ya-ling", relation: "Daughter" }, cases: ["false_alarms"], lastVisitDaysAgo: 13, wake: 6, sleep: 23, activity: 1.1, incidentRate: 0.12 },
  { id: "e-12", name: "Cheng Pao-yu", age: 89, simulated: true, houseNo: 5, district: "Xiangshan", notes: "Family lives in Taichung.", rooms: ALL_ROOMS, family: { name: "Cheng Wei-lun", relation: "Son" }, cases: ["nobody_reached"], lastVisitDaysAgo: 10, wake: 7, sleep: 21, activity: 0.85, incidentRate: 0.1 },
  { id: "e-13", name: "Hsieh Mei-chu", age: 81, simulated: true, houseNo: 47, district: "North", notes: "Kitchen radar was moved in November.", rooms: ALL_ROOMS, family: { name: "Hsieh Chun-hung", relation: "Son" }, cases: ["sensor_offline"], lastVisitDaysAgo: 7, wake: 6, sleep: 22, activity: 1, incidentRate: 0.09 },
  { id: "e-14", name: "Kuo Chien-hung", age: 84, simulated: true, houseNo: 21, district: "East", notes: "Prefers visits in the afternoon.", rooms: ALL_ROOMS, family: { name: "Kuo Shu-ping", relation: "Daughter" }, cases: ["overdue"], lastVisitDaysAgo: 41, wake: 7, sleep: 23, activity: 1, incidentRate: 0.09 },
  { id: "e-15", name: "Lai Shu-chen", age: 72, simulated: true, houseNo: 38, district: "North", notes: "Recently moved in.", rooms: ALL_ROOMS, family: { name: "Lai Po-han", relation: "Son" }, cases: [], lastVisitDaysAgo: 3, wake: 6, sleep: 23, activity: 1.15, incidentRate: 0.08 },
];
