# RBI Withdrawn Status Evidence: Pre-2016 KYC Master Circulars (21 Instruments)

All **21** pre-2016 RBI KYC Master Circulars in `vaquill/open-india-law` (`v2026.08`) carry upstream `act_status: in_force`.
During initial corpus auditing, each circular below was checked against RBI's official **Circulars Withdrawn** registry (`https://rbi.org.in/scripts/NotificationUserWithdrawnCircular.aspx`) and its individual RBI `source_url` page; all 21 are listed as withdrawn on RBI's portal (whose Date column records the circular's own issue date) and are repealed by the November 28, 2025 KYC Master Directions (`knowledge/series.yaml`).

> **Verification split:** `banks_dbod` (`7` consecutive edges, including `9031 -> 9848`) and `ucb_ubd` (`4` consecutive edges) carry explicit `cover_letter` citations (`11/17` consecutive MC edges, `verified: true`). The `6` `nbfc_dnbs` consecutive edges use generic RBI cover-letter wording (`basis: series_convention`, `verified: false`), and the two `2015` consolidation edges (`8982 -> 9848`, `9074 -> 9848`) use `basis: applicability_scope` (`verified: false` — `9848` addressees and Application paragraph cover UCBs/RRBs without explicitly naming those prior circulars; see `knowledge/evidence/9848.md`).

| # | Series | `rbi_id` | Circular Reference (`rbi_ref`) | Issue Date | Dataset `act_id` | RBI Page |
|---:|---|---:|---|---|---|---|
| 1 | `banks_dbod` | `4354` | `DBOD.AML.BC.No.12/14.01.001/2008-09` | `2008-07-01` | `REG_RBI_85454` | [RBI #4354](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=4354&Mode=0) |
| 2 | `banks_dbod` | `5134` | `DBOD.AML.BC.No.2/14.01.001/2009-10` | `2009-07-01` | `REG_RBI_73ikyc010709f` | [RBI #5134](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=5134&Mode=0) |
| 3 | `banks_dbod` | `5783` | `DBOD.AML.BC.No.2/14.01.001/2010-11` | `2010-07-01` | `REG_RBI_mckyca010710f` | [RBI #5783](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=5783&Mode=0) |
| 4 | `banks_dbod` | `6520` | `DBOD.AML.BC.No.2/14.01.001/2011-12` | `2011-07-01` | `REG_RBI_72cy300611f` | [RBI #6520](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=6520&Mode=0) |
| 5 | `banks_dbod` | `7361` | `DBOD.AML.BC.No.11/14.01.001/2012-13` | `2012-07-02` | `REG_RBI_45ml010712fl` | [RBI #7361](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=7361&Mode=0) |
| 6 | `banks_dbod` | `8179` | `DBOD.AML.BC.No.24/14.01.001/2013-14` | `2013-07-01` | `REG_RBI_94cf010713fl` | [RBI #8179](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=8179&Mode=0) |
| 7 | `banks_dbod` | `9031` | `DBOD.AML.BC.No.22/14.01.001/2014-15` | `2014-07-01` | `REG_RBI_70mk010714fl` | [RBI #9031](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=9031&Mode=0) |
| 8 | `banks_dbod` | `9848` | `DBR.AML.BC.No.15/14.01.001/2015-16` | `2015-07-01` | `REG_RBI_42am69d4f812cc124178937dfd5cfd37fe7e` | [RBI #9848](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=9848&Mode=0) |
| 9 | `nbfc_dnbs` | `5083` | `DNBS (PD) CC No. 151/03.10.42/2009-10` | `2009-07-01` | `REG_RBI_9kycmc010709` | [RBI #5083](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=5083&Mode=0) |
| 10 | `nbfc_dnbs` | `5809` | `DNBS (PD) CC No.184/03.10.42/2010-11` | `2010-07-01` | `REG_RBI_24kyf010710f` | [RBI #5809](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=5809&Mode=0) |
| 11 | `nbfc_dnbs` | `6575` | `DNBS (PD) CC No.231/03.10.42/2011-12` | `2011-07-01` | `REG_RBI_25ky010711f` | [RBI #6575](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=6575&Mode=0) |
| 12 | `nbfc_dnbs` | `7400` | `DNBS (PD) CC No.285/03.10.42/2012-13` | `2012-07-02` | `REG_RBI_34mcky020712` | [RBI #7400](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=7400&Mode=0) |
| 13 | `nbfc_dnbs` | `8168` | `DNBS (PD) CC No.339/03.10.42/2013-14` | `2013-07-01` | `REG_RBI_41yc01072013kf` | [RBI #8168](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=8168&Mode=0) |
| 14 | `nbfc_dnbs` | `9081` | `DNBS (PD) CC No. 387/03.10.42/2014-15` | `2014-07-01` | `REG_RBI_56kycgaml020714` | [RBI #9081](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=9081&Mode=0) |
| 15 | `nbfc_dnbs` | `9914` | `DNBR (PD) CC No. 051/03.10.119/2015-16` | `2015-07-01` | `REG_RBI_108kyf7989c864e6f41f1be1b5326c9ba5212` | [RBI #9914](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=9914&Mode=0) |
| 16 | `rrb_rpcd` | `9074` | `RPCD.RRB.RCB.AML.BC.No.02/07.51.018/2014-15` | `2014-07-01` | `REG_RBI_92my30062014fs` | [RBI #9074](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=9074&Mode=0) |
| 17 | `ucb_ubd` | `5835` | `UBD.BPD.(PCB).MC.No.16/12.05.001/2010-2011` | `2010-07-01` | `REG_RBI_98uky010710f` | [RBI #5835](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=5835&Mode=0) |
| 18 | `ucb_ubd` | `6545` | `UBD.BPD.(PCB).MC.No.16/12.05.001/2011-2012` | `2011-07-01` | `REG_RBI_79kc010711fl` | [RBI #6545](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=6545&Mode=0) |
| 19 | `ucb_ubd` | `7367` | `UBD.BPD.(PCB).MC.No.16/12.05.001/2012-13` | `2012-07-02` | `REG_RBI_55ml010712fl` | [RBI #7367](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=7367&Mode=0) |
| 20 | `ucb_ubd` | `8127` | `UBD.BPD.(PCB).MC.No.16/12.05.001/2013-14` | `2013-07-01` | `REG_RBI_31ubm010713f` | [RBI #8127](https://rbi.org.in/Scripts/NotificationUser.aspx?Id=8127&Mode=0) |
| 21 | `ucb_ubd` | `8982` | `UBD.BPD.(PCB).MC.No.16/12.05.001/2014-15` | `2014-07-01` | `REG_RBI_27ubdm240614` | [RBI #8982](https://rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?Id=8982&Mode=0) |

## Summary by Series
- `banks_dbod`: `8` editions (`2008-07-01` to `2015-07-01`, `rbi_id` `4354` -> `9848`)
- `nbfc_dnbs`: `7` editions (`2009-07-01` to `2015-07-01`, `rbi_id` `5083` -> `9914`)
- `ucb_ubd`: `5` editions (`2010-07-01` to `2014-07-01`, `rbi_id` `5835` -> `8982`)
- `rrb_rpcd`: `1` edition (`2014-07-01`, `rbi_id` `9074`)
- **Total:** `21` Master Circulars — all checked against `NotificationUserWithdrawnCircular.aspx`.
