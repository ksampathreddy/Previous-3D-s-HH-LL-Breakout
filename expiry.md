# Futures Contract Expiry & Roll Reference

> **Disclaimer:** This table is a working reference for roll/expiry logic. Items marked *"verify"* or *"per official calendar"* must be confirmed against the current exchange (CME/COMEX/CBOT/NYMEX/ICE/Eurex) contract specifications before use in production. Physical-delivery contracts must be exited **at least 1 business day before First Notice Day (FND)** to avoid delivery.

## Metals (COMEX)

| Symbol | Months (standard cycle) | Settlement | First Notice Day (FND) | Last Trade Date | Roll Trigger | Exchange |
|---|---|---|---|---|---|---|
| SI.c.0 / SI.c.1 | H,K,N,U,Z *(verify additional)* | Physical | Last business day of month prior to delivery month | 3rd-to-last business day of delivery month | Exit ≥1 business day before FND | COMEX |
| GC.c.0 / GC.c.1 | G,J,M,Q,V,Z *(verify additional)* | Physical | Last business day of month prior to delivery month | 3rd-to-last business day of delivery month | Exit ≥1 business day before FND | COMEX |
| HG.c.0 / HG.c.1 | H,K,N,U,Z *(verify additional)* | Physical | Per official COMEX/CME notice schedule — **do not assume prior-month-end** | 3rd-to-last business day of delivery month | Exit ≥1 business day before FND (use COMEX schedule) | COMEX |

## Grains & Oilseeds (CBOT)

| Symbol | Months (standard cycle) | Settlement | First Notice Day (FND) | Last Trade Date | Roll Trigger | Exchange |
|---|---|---|---|---|---|---|
| ZC.c.0 / ZC.c.1 | H,K,N,U,Z | Physical | Last business day of month prior to delivery month | Business day before 15th of contract month | Exit ≥1 business day before FND | CBOT |
| ZW.c.0 / ZW.c.1 | H,K,N,U,Z | Physical | Last business day of month prior to delivery month | Business day before 15th of contract month | Exit ≥1 business day before FND | CBOT |
| KE.c.0 / KE.c.1 | H,K,N,U,Z | Physical | Last business day of month prior to delivery month | Business day before 15th of contract month | Exit ≥1 business day before FND | CBOT (KC HRW) |
| ZL.c.0 / ZL.c.1 | F,H,K,N,Q,U,V,Z | Physical | Last business day of month prior to delivery month | Business day before 15th of contract month | Exit ≥1 business day before FND | CBOT |

## Interest Rates (CBOT)

| Symbol | Months (standard cycle) | Settlement | First Notice Day (FND) | Last Trade Date | Roll Trigger | Exchange |
|---|---|---|---|---|---|---|
| ZN.c.0 / ZN.c.1 | H,M,U,Z | Physical | Last business day of month prior to delivery month | 7th business day before last business day of delivery month | Exit ≥1 business day before FND | CBOT |
| ZB.c.0 / ZB.c.1 | H,M,U,Z | Physical | Last business day of month prior to delivery month | 7th business day before last business day of delivery month | Exit ≥1 business day before FND | CBOT |

## Livestock (CME)

| Symbol | Months (standard cycle) | Settlement | First Notice Day (FND) | Last Trade Date | Roll Trigger | Exchange |
|---|---|---|---|---|---|---|
| LE.c.0 / LE.c.1 | G,J,M,Q,V,Z | Physical | First business day following the first Friday of contract month (Rule 10104.A) | Last business day of contract month | Exit ≥1 business day before FND (early in the month) | CME |
| HE.c.0 / HE.c.1 | G,J,K,M,N,Q,V,Z | Cash — no delivery | N/A | 10th business day of contract month | No delivery risk | CME |
| GF.c.0 / GF.c.1 | F,H,J,K,Q,U,V,X | Cash — no delivery | N/A | Last Thursday of contract month (except where CME holiday rules require adjustment) | No delivery risk | CME |

## Energy (NYMEX)

| Symbol | Months (standard cycle) | Settlement | First Notice Day (FND) | Last Trade Date / Termination | Roll Trigger | Exchange |
|---|---|---|---|---|---|---|
| CL.c.0 / CL.c.1 | All consecutive months *(verify deferred strip)* | Physical | Per CME delivery procedures — **do not assume prior-month-end** | Terminates 3 business days before the 25th of the month preceding delivery (back to preceding business day if 25th isn't a business day) | Exit before termination | NYMEX |
| NG.c.0 / NG.c.1 | All consecutive months *(verify deferred strip)* | Physical | Per CME delivery procedures | Terminates 3 business days before the 1st calendar day of the delivery month (roll back for weekends/holidays) | Exit before termination | NYMEX |

## Softs (ICE US)

| Symbol | Months (standard cycle) | Settlement | First Notice Day (FND) | Last Trade Date | Roll Trigger | Exchange |
|---|---|---|---|---|---|---|
| KC.c.0 / KC.c.1 | H,K,N,U,Z | Physical | Per annual ICE Coffee "C" delivery calendar | Per annual ICE delivery calendar | Exit per ICE calendar | ICE US |
| CC.c.0 / CC.c.1 | H,K,N,U,Z | Physical | Per annual ICE Cocoa delivery calendar | Per annual ICE delivery calendar | Exit per ICE calendar | ICE US |
| SB.c.0 / SB.c.1 | H,K,N,V | Physical | Near last business day of month preceding delivery — confirm via ICE calendar | Per annual ICE Sugar No.11 calendar | Exit per ICE calendar | ICE US |

## FX / Currencies (CME)

| Symbol | Months (standard cycle) | Settlement | First Notice Day (FND) | Last Trade Date / Termination | Roll Trigger | Exchange |
|---|---|---|---|---|---|---|
| 6A.c.0 / 6A.c.1 | H,M,U,Z | Physical (deliverable, no commodity FND) | None | Terminates 2 business days before 3rd Wednesday | Exit by last trade day | CME |
| 6B.c.0 / 6B.c.1 | H,M,U,Z | Physical (deliverable, no commodity FND) | None | Terminates 2 business days before 3rd Wednesday | Exit by last trade day | CME |
| 6C.c.0 / 6C.c.1 | H,M,U,Z | Physical (deliverable, no commodity FND) | None | Terminates 2 business days before 3rd Wednesday | Exit by last trade day | CME |
| 6E.c.0 / 6E.c.1 | H,M,U,Z | Physical (deliverable, no commodity FND) | None | Terminates 2 business days before 3rd Wednesday | Exit by last trade day | CME |
| 6J.c.0 / 6J.c.1 | H,M,U,Z | Physical (deliverable, no commodity FND) | None | Terminates 2 business days before 3rd Wednesday | Exit by last trade day | CME |
| 6N.c.0 / 6N.c.1 | H,M,U,Z | Physical (deliverable, no commodity FND) | None | Terminates 2 business days before 3rd Wednesday | Exit by last trade day | CME |
| 6S.c.0 / 6S.c.1 | H,M,U,Z | Physical (deliverable, no commodity FND) | None | Terminates 2 business days before 3rd Wednesday | Exit by last trade day | CME |
| 6M.c.0 / 6M.c.1 | H,M,U,Z *(confirm serial months from current CME specs)* | Physical (deliverable, no commodity FND) | None | Terminates 2 business days before 3rd Wednesday | Exit by last trade day | CME |

## Equity Index (Cash-settled)

| Symbol | Months (standard cycle) | Settlement | First Notice Day (FND) | Last Trade Date | Roll Trigger | Exchange |
|---|---|---|---|---|---|---|
| ES.c.0 / ES.c.1 | H,M,U,Z | Cash — no delivery | N/A | 3rd Friday, 8:30 CT SOQ | No delivery risk; roll for liquidity | CME |
| NQ.c.0 / NQ.c.1 | H,M,U,Z | Cash — no delivery | N/A | 3rd Friday, 8:30 CT SOQ | No delivery risk | CME |
| YM.c.0 / YM.c.1 | H,M,U,Z | Cash — no delivery | N/A | 3rd Friday, 8:30 CT SOQ | No delivery risk | CBOT |
| RTY.c.0 / RTY.c.1 | H,M,U,Z | Cash — no delivery | N/A | 3rd Friday, 8:30 CT SOQ | No delivery risk | CME |
| FDAX.c.0 / FDAX.c.1 | H,M,U,Z | Cash — no delivery | N/A | 3rd Friday of maturity month (or preceding exchange day if holiday); settles via official DAX opening auction | No delivery risk | Eurex |

## Month Code Legend

| Code | Month | Code | Month |
|---|---|---|---|
| F | January | N | July |
| G | February | Q | August |
| H | March | U | September |
| J | April | V | October |
| K | May | X | November |
| M | June | Z | December |
