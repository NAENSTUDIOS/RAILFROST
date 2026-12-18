# RAILFROST — Indian Railway Operating Model Research

> **Advisory Digital Twin Boundary:** RAILFROST is an advisory simulation and decision-support platform. It is **not** affiliated with Indian Railways, CRIS, NTES, FOIS, RTIS, or COA, and never issues real signalling, interlocking, gate, or train-control commands.

## 1. Official & Authoritative Sources Consulted

1. **CRIS Control Office Application (COA):** [https://cris.org.in/loadpage?page=proCOA](https://cris.org.in/loadpage?page=proCOA)
2. **CRIS Freight Operations Information System (FOIS):** [https://cris.org.in/loadpage?page=proFOIS](https://cris.org.in/loadpage?page=proFOIS)
3. **CRIS Real Time Train Information System (RTIS):** [https://cris.org.in/loadpage?page=proRTIS](https://cris.org.in/loadpage?page=proRTIS)
4. **CRIS National Train Enquiry System (NTES):** [https://cris.org.in/loadpage?page=proNTES](https://cris.org.in/loadpage?page=proNTES)
5. **Indian Railways Operating Department (Northern Railway):** [https://nr.indianrailways.gov.in/ministry/our-division/preview/823](https://nr.indianrailways.gov.in/ministry/our-division/preview/823)
6. **Indian Railways Signal Engineering Manual (IRSEM) Part II — Chapter 20 (Automatic Block Signalling):** [https://rb.indianrailways.gov.in/uploads/codesmanual/SEM-II/SignalEngineering%20ManualIICh20_data.htm](https://rb.indianrailways.gov.in/uploads/codesmanual/SEM-II/SignalEngineering%20ManualIICh20_data.htm)
7. **Indian Railways Signal Engineering Manual (IRSEM) Part II — Chapter 21 (Relay & Electronic Interlocking):** [https://rb.indianrailways.gov.in/uploads/codesmanual/SEM-II/SignalEngineering%20ManualIICh21_data.htm](https://rb.indianrailways.gov.in/uploads/codesmanual/SEM-II/SignalEngineering%20ManualIICh21_data.htm)
8. **Indian Railways Permanent Way Manual (IRPWM) — Chapter 9 (Level Crossings):** [https://rb.indianrailways.gov.in/uploads/codesmanual/IRPWM/PermanentWayManualCh9_data.htm](https://rb.indianrailways.gov.in/uploads/codesmanual/IRPWM/PermanentWayManualCh9_data.htm)
9. **Indian Railways Goods & Freight Operations (West Central Railway):** [https://wcr.indianrailways.gov.in/ministry/our-department/preview/486](https://wcr.indianrailways.gov.in/ministry/our-department/preview/486)
10. **Indian Railways Control Organization & Operating Manual (North Western Railway):** [https://nwr.indianrailways.gov.in/uploads/files/1380695899973-operating%20manual.pdf](https://nwr.indianrailways.gov.in/uploads/files/1380695899973-operating%20manual.pdf)

---

## 2. Conceptual Relationship: COA, FOIS, RTIS, and NTES

- **COA (Control Office Application)** is the divisional nerve center across Indian Railways' 68 divisions. It replaces paper Train Signal Registers (TSR) and pencil control charts with digital section control charts, capturing actual arrivals/departures, line/block occupancy, caution orders, engineering blocks, and providing Decision Support for **crossing** and **precedence**.
- **FOIS (Freight Operations Information System)** manages freight rakes, wagon consists, terminal loading/unloading, goods sheds, and commercial billing, exchanging freight consist and yarding data with COA so controllers regulate goods trains alongside passenger services.
- **RTIS (Real-Time Train Information System)** uses locomotive-mounted GPS/satellite units (with ISRO) to feed automated position and speed updates into COA.
- **NTES (National Train Enquiry System)** is the public-facing passenger enquiry layer deriving live running status, ETA/ETD, platform numbers, diversions, and cancellations from COA.

---

## 3. Core Railway Operating Concepts & RAILFROST Representation

### 3.1 Network Topology
- **Divisions, Corridors & Routes:** Operating areas containing ordered **track segments** and **block sections**.
- **Single-Line vs. Double/Multiple-Line Sections:**
  - *Single-line*: Exclusive mutual-exclusion block section; opposing trains cannot occupy the same block simultaneously and must cross at **passing loops** / crossing stations.
  - *Double/Multiple-line*: Directional Up/Down tracks enforcing headway, route locking, and **crossover** / **junction** conflict checks.
- **Stations, Junctions, Platforms, Loops, Sidings, Yards & Terminals:**
  - Stations contain **platforms** (passenger boarding/alighting), **loop lines** (overtaking/crossing), **sidings**, **goods yards** (shunting/stabling), and **freight terminals** (loading/unloading).
  - **Engineering Blocks / Caution Orders:** Maintenance possessions or speed restrictions that reduce section capacity or close specific lines/platforms.

### 3.2 Passenger vs. Freight Operations
- **Passenger Services:** Timetable-driven (origin, ordered intermediate stoppages, destination, scheduled arrival/departure, dwell, platform assignment, coach rake). Subject to punctuality, connection/transfer feasibility, and accessibility constraints.
- **Freight Services:** Consignment- and rake-driven (container, bulk, parcel/mixed). Defined by **locomotive**, **wagon type/count**, **rake formation**, **origin/destination terminals**, **loading/unloading duration**, **yard shunting**, and **interchange/delivery status**. Freight trains compete for the exact same block sections, junctions, and loops as passenger trains, typically yielding precedence to higher-priority express/mail passenger services.
- **Other Operational Movements:** Engineering/work trains, light locomotives, and yard pilots—tracked distinctly from passenger services.

### 3.3 Train Crossing, Precedence, and Regulation
- **Crossing (Single-Line):** Two opposing trains scheduled to meet on a single-line corridor are regulated at a crossing station with an available passing loop; one train is held in the loop while the other clears the main line.
- **Precedence (Overtaking):** A faster/higher-priority train overtakes a slower train (e.g., freight or stopping passenger) held in a loop line.
- **Resource Reservation & Release:** A train reserves its next block section, junction route, and target platform/loop before entry and releases occupied resources only after clearing them.

### 3.4 Signalling, Interlocking & Level Crossings
- **Block Occupancy & Route Locking (IRSEM Ch. 20–21):** Tracks/axles detect occupancy; interlocking prevents conflicting routes from being set simultaneously.
- **Railway-Road Level Crossings (IRPWM Ch. 9):** Modeled separately from train-to-train crossings. Rail traffic holds precedence; interlocked gates must be verified `CLOSED_LOCKED` against road traffic before a synthetic movement is permitted. `UNKNOWN`, `FAULT`, or `STALE` gate states never count as safe clearance.

### 3.5 Passenger Information Workflow
- Authenticated passengers select a journey by **origin, destination, travel date, and scheduled service/connection**—never via an internal simulation access code.
- Journey state (`PLANNED`, `UPCOMING`, `ACTIVE`, `IN_TRANSIT`, `DELAYED`, `CONNECTION_AT_RISK`, `DISRUPTED`, `COMPLETED`, `CANCELLED`) updates automatically from backend train-run events, preserving `UNKNOWN` / `STALE` semantics for unverified accessibility or missing telemetry.

---

## 4. What Cannot Be Implemented Without Official Integrations

- Live NTES/COA/RTIS/FOIS feeds, real-time GPS locomotive telemetry, actual PNR/PRS ticket confirmation or seat inventory, and physical S&T interlocking/axle-counter/gate actuation.
- All RAILFROST network topology, timetables, train runs, freight consignments, and disruptions are explicitly labelled **synthetic (`DEMO_DATA` / `SIMULATED`)**.
