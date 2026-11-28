# BluesMTIoT_V1_DustStation_Matrix_V1

Firmware, AWS Cloud Pipeline, and Interactive Web Dashboard for the **Custom Notecarrier-MT (`STM32L073CBT6`)** powering the **Construction Site Dust & Air Quality Monitoring Station (Dust Station v1)**.

---

## 1. End-to-End System Architecture

### Outbound Telemetry Pipeline (Sensor $\rightarrow$ Cloud $\rightarrow$ Dashboard)
`Particles Plus 9000 OEM Sensor` $\xrightarrow{\text{RS-485 Modbus RTU}}$ `STM32L073 (Notecarrier-MT)` $\xrightarrow{\text{I2C1 (note-c)}}$ `Blues Notecard (sensors.qo)` $\xrightarrow{\text{LTE}}$ `Blues Notehub.io` $\xrightarrow{\text{HTTPS Route}}$ `AWS Lambda (DustStationIngest)` $\rightarrow$ `AWS DynamoDB (5 Tables)` $\xrightarrow{\text{DustStationQuery Lambda}}$ `Web Dashboard (dashboard.html)`

### Inbound Command Pipeline (Dashboard $\rightarrow$ Cloud $\rightarrow$ Notecarrier)
`Web Dashboard (dashboard.html)` $\xrightarrow{\text{HTTPS}}$ `AWS Lambda (DustStationCommand)` $\xrightarrow{\text{Auth Check}}$ `AWS DynamoDB (CustomerAccounts)` $\xrightarrow{\text{Notehub REST API}}$ `Blues Notehub.io (data.qi)` $\xrightarrow{\text{LTE}}$ `Blues Notecard` $\xrightarrow{\text{PB5 ATTN Rising Edge + I2C1}}$ `STM32L073 (processInboundNotes)`

---

## 2. Custom Notecarrier-MT Hardware Architecture

* **Microcontroller**: `U2` — STMicroelectronics `STM32L073CBT6` (Cortex-M0+, LQFP48, 128 KB Flash, 20 KB RAM).
* **Clocks**:
  * **HSE (`PH0-OSC_IN`)**: `U30` — 8 MHz external SMD oscillator (`HSE_BYPASS` $\rightarrow$ PLL $\rightarrow$ 16 MHz `SYSCLK`).
  * **LSE (`PC14-OSC32_IN`)**: `U7` — 32.768 kHz external oscillator (`LSE_BYPASS`) for the hardware RTC.
  * Both oscillators are powered by the always-on `3p3_SW` rail so timekeeping continues during `STOP` mode.
* **Power Rails & Control Pins**:
  * **`3p3_SW` (`U16`, `ADP2108AUJZ-3.3`)**: Always-on 3.3V buck regulator supplying the STM32, oscillators, logic gates, and Notecard `VIO_P`.
  * **`3p0_GEN` (`U34`, `SIP32431DR3` Load Switch)**: Controlled by **`PA7` (`GEN_PWR_EN`)**. Supplies switched power to the on-board RS-485 transceiver (`U19`), external SPI2 EEPROM (`U12`), and the external `USART2` IrDA/RS-485 transceiver board (`U9`). Turned **OFF** before entering `STOP` mode and powered **ON** immediately upon wakeup.
  * **`3p6V_VMODEM` (`U6`, `TPS63020` Buck-Boost)**: Supplies the Blues Notecard `VMODEM_P` rail via fuse `U15`. (`R12` 0 $\Omega$ to `PA5` / `POWERUP_NC_EN` is unpopulated so `U6.EN` is pulled high to `3p3_SW` via 200 k$\Omega$ `R30`, keeping the Notecard powered during STM32 `STOP` mode).
  * **Input Protection (`U28`, `DMP2130L-7` P-FET)**: `R37` (10 k$\Omega$) is unpopulated on Rev 1 hardware.
  * **Battery Monitor**: Switched voltage divider (`R38` 100 k$\Omega$ / `R39` 200 k$\Omega$) enabled by **`PA0` (`BATT_MON_EN`)** and read on **`PA1` (`BATT_MON`)**.
* **Communication Interfaces**:
  * **`LPUART1` (`PB11` TX, `PB10` RX, `PB12` `LPUART1_DE`)**: Half-duplex RS-485 via `U19` (`ST4E1240DT`) with 120 $\Omega$ termination (`R22`) to daisy-chained 3-pin Molex Picoblade connectors `U3` and `U21` (115200 baud, 8-N-1).
  * **`USART2` (`PA2` TX, `PA3` RX, `PA4` `USART2_SD_DE`)**: Routed to 6-pin connector `U9` for local laptop diagnostics via either an external **IrDA board** (`#define IR_USART2` in `defines.h`) or wired **Pogo RS-485 board** (`#define POGO_USART2`), running at 115200 baud, 8-N-1.
  * **`I2C1` (`PA9` SCL, `PA10` SDA)**: Communicates with the Blues Wireless Notecard (`U1`, 7-bit I2C address `0x17`) using the official `note-c` library. Hardware reset on **`PB4` (`RESET_NC_RST_BAR`)**.
  * **`SPI2` (`PB13` SCK, `PB14` MISO, `PB15` MOSI, `PB0` `SPI2_CS_BAR`)**: Connected to on-board 32-Mbit SPI Page EEPROM `U12` (`M95P32-EXMNT/E`).
* **Wakeup Interrupts**:
  * **`PB2` (`IR_WAKE_UP`, `EXTI2_3_IRQn`)**: Falling-edge wakeup from the external IR wakeup photodiode (`U4` $\rightarrow$ `R8`, pulled up to `3p3_SW` via 1 M$\Omega$ `R13`; configured with `GPIO_NOPULL`). Wakes the STM32 from `STOP` mode when the host laptop transmits $\ge 12$ leading `0x00` bytes over IrDA.
  * **`PB5` (`ATTN_EXT15`, `EXTI4_15_IRQn`)**: Rising-edge wakeup (`GPIO_MODE_IT_RISING`, external 100 k$\Omega$ `R16`) driven by the Blues Notecard `ATTN_P` pin when inbound `data.qi` commands arrive from Notehub.io.
  * **RTC WakeUp Timer (`RTC_IRQn`)**: Wakes the STM32 at the exact scheduled epoch (`SysState.next_sample_epoch`) to initiate a dust sampling cycle.
* **Status LEDs**:
  * **`PA8` (`LED_B`)**: Blinks 5 times fast on cold boot, 3 times slowly once Notecard I2C communication (`0x17`) is verified, and turns **solid ON whenever Live Mode (`"power_mode": "live"`) is active** (and OFF in Battery Saver Mode).
  * **`PB8` (`LED_C`)**: Solid ON while a 7-second dust sample is actively running.
  * **`PA11` (`LED_A`)**: Awake indicator (inactive on Rev 1 PCB as `VDD_USB` Pin 36 is unconnected).
  * **Multi-Color RGB LED (`U18` / `U17` driven via inverting Schmitt trigger `U5`, `SN74LVC3G14DCUR`)**:
    * **`PA15` (`MULTI_RED`)**, **`PB3` (`MULTI_GREEN`)**, **`PB7` (`MULTI_BLUE`)**.
    * Active-HIGH at the MCU pin (`GPIO_PIN_SET` = LED ON, `GPIO_PIN_RESET` = LED OFF).
    * `MULTI_GREEN` blinks 5 times fast when Notecard `card.version` succeeds; `MULTI_BLUE` flashes once (100 ms) when a dust reading is queued to the Notecard or when `PB5` (`ATTN`) triggers.

---

## 3. Firmware & Cloud Repository Structure

| Path | Description |
| :--- | :--- |
| `Core/Inc/defines.h` | Selects `IR_USART2` vs. `POGO_USART2`, defines binary frame constants (`DLE=0x10`, `STX=0x02`, `SOURCE=0x95`, `DEST=0x00`), message IDs, and timing parameters (`INACTIVITY_SLEEP_MS=1000`, `DEFAULT_SAMPLE_INTERVAL_SEC=300`, `DEFAULT_SAMPLE_DURATION_SEC=7`). |
| `Core/Inc/globals.h` & `Core/Src/globals.c` | Global state structures for `Lpuart1`, `Usart2`, `Time`, `Counter`, and `SysState`. |
| `Core/Inc/particle_sensor.h` & `Core/Src/particle_sensor.c` | Modbus RTU master driver for the **Particles Plus 9000 Series OEM** sensor (Slave ID `247` / `0xF7`). |
| `Core/Inc/lpuart1.h` & `Core/Src/lpuart1.c` | Multi-protocol RS-485 driver for `LPUART1` supporting dynamic switching between `BUS_PROTOCOL_PROPRIETARY`, `BUS_PROTOCOL_MODBUS_DUST`, and `BUS_PROTOCOL_MODBUS_PID`. |
| `Core/Inc/usart2.h` & `Core/Src/usart2.c` | Local diagnostic driver for `USART2` (IrDA / Pogo RS-485). |
| `Core/Inc/process.h` & `Core/Src/process.c` | Packet router handling `VERSION_QUERY` (`0x01`), `TIME_QUERY` (`0x0F`), `TIME_SET` (`0x11`), `DUST_QUERY` (`0x12`), and `DUST_ASCII_QUERY` (`0x14`). |
| `Core/Inc/rtc.h` & `Core/Src/rtc.c` | LSE-backed RTC driver with Backup Register guard (`RTC_BKP_DR0 == 0x32F2`) and pure-integer `RTC_GetEpochSeconds()`. |
| `Core/Src/main.c` | System initialization, Notecard I2C hooks, `Notecard_SendDustReading()`, `processInboundNotes()` (`led`, `interval_sec`, and `power_mode` `live`/`battery` switching), `Enter_Stop_Mode()`, and non-blocking sampling state machine. |
| `Cloud_Dashboard/dashboard.html` | Self-contained, dark-theme interactive web dashboard with Esri street/satellite GPS maps, Chart.js time-series graphs, multi-station selector, DynamoDB table explorer, CSV export, and remote `data.qi` command panel. |
| `Cloud_Dashboard/aws_lambda/DustStationIngest.py` | AWS Lambda function receiving `sensors.qo` events from Notehub.io HTTPS Route and writing into `DustStationData`, `SystemData`, and `DeviceSessions`. |
| `Cloud_Dashboard/aws_lambda/DustStationQuery.py` | AWS Lambda function authenticating customer `access_token` against `CustomerAccounts` and returning station sessions and telemetry for the dashboard. |
| `Cloud_Dashboard/aws_lambda/DustStationCommand.py` | AWS Lambda function verifying device ownership and pushing inbound `data.qi` commands (`led`, `interval_sec`, `duration_sec`, `power_mode`) to Notehub.io via REST API. |

---

## 4. AWS DynamoDB Multi-Tenant Schema (5 Tables)

1. **`CustomerAccounts`** (`PK: access_token` [String]):
   * Maps each customer's unique login token (e.g., `CUST-A-2026`) to `customer_name`, `account_status`, `created_at`, and their authorized `device_ids` list.
2. **`DeviceSessions`** (`PK: device_id` [String], `SK: session_start_time` [Number]):
   * Tracks deployment metadata per station (`status`, `notesName`, `notesLocation`, `notesNote`, `sample_interval_sec`, `sample_duration_sec`, `record_count`, `last_seen`, `latest_lat`, `latest_lon`).
3. **`DustStationData`** (`PK: device_id` [String], `SK: timestamp` [Number]):
   * Stores timestamped Particles Plus readings (`rec`, `pm2_5`, `pm10`, `counts`, `flow`, `dur_s`, `err`, `stm32_ts`, `gps_lat`, `gps_lon`).
4. **`PIDData`** (`PK: device_id` [String], `SK: timestamp` [Number]):
   * Dedicated table for photo-ionization detector VOC readings (`rec`, `voc_ppb`, `voc_ppm`, `pid_temp_c`, `pid_humidity_pct`, `lamp_status`, `err`, `gps_lat`, `gps_lon`).
5. **`SystemData`** (`PK: device_id` [String], `SK: timestamp` [Number]):
   * Stores station hardware health diagnostics (`pump_flow_ml_min`, `battery_voltage`, `system_temperature`, `cellular_bars`, `error_code`).

---

## 5. Supported Inbound `data.qi` Commands (`processInboundNotes`)

* **Switch to Live Maintenance Mode (`continuous` LTE, ~2s latency, `LED_B` solid ON)**:
  `{"power_mode": "live"}`
* **Switch to Battery Saver Mode (`periodic` LTE + periodic GPS, `LED_B` OFF)**:
  `{"power_mode": "battery"}`
* **Remote Multi-Color LED Control**:
  `{"led": "on"}` / `{"led": "off"}`
* **Update Sampling Interval (20s – 3600s)**:
  `{"interval_sec": 300}`
