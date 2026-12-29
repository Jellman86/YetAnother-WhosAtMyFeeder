# Contributors

Thanks to everyone who raises issues, tests fixes, and follows up with feedback.

Reports, recordings, support bundles and retests help reproduce problems and check whether a fix holds. Credit here does not mean every reported issue is resolved.

## Community Thanks

- [@Milirey](https://github.com/Milirey)
  Thanks for detailed reports, screenshots, logs and dev-build testing, including the
  [backfill and live-feed failure report (#490)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/490).
  Those diagnostic bundles helped shape worker isolation and bounded recovery; the original
  EVA-02/Intel GPU fault still needs confirmation on the reported hardware.
- [@tomvlf](https://github.com/tomvlf)
  Thanks for early bug reports and UX feedback that helped improve the app.
- [@jeremyheslop](https://github.com/jeremyheslop)
  Thanks for clear bug reports and practical UI/backend fix feedback.
- [@byrnes-patrick](https://github.com/byrnes-patrick)
  Thanks for issue reports, diagnostic bundles and retests for video analysis and
  blocked labels, the [Garden review snapshot report (#698)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/698),
  the [storage measurement report (#755)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/755),
  the [leaderboard failure report (#762)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/762)
  and the [distance units report (#911)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/911).
  Thanks also for the [Health issues report (#1191)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1191), with a diagnostics file that showed a slow save
  blamed on disk space, a storage measurement that never finished, and routine Frigate clip misses raised as faults.
- [@aav7fl](https://github.com/aav7fl)
  Thanks for the [multi-bird photograph report (#481)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/481),
  original clips, screenshots, support bundles and follow-up testing. That evidence exposed
  species/photo mismatches and disabled photo retention, and informed the follow-up
  [video-decoding work (#576)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/576)
  and [retention controls (#622)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/622).
  Thanks also for the [Intel GPU stall investigation (#712)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/712),
  with diagnostic bundles, kernel logs, analysis and repeated retests, which led to the GPU recovery
  work and the open [FP16 proposal (#723)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/723),
  the [GPU telemetry report and retests (#778)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/778),
  and testing the [quarantine work (#722)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/722).
  Thanks also for the [xe GPU counter-wrap diagnosis (#944)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/944),
  with a diagnostics bundle and several days of retesting, for the requests to
  [keep history past retention (#949)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/949)
  and to [ask the API for today (#950)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/950),
  both confirmed on the development image, and for reporting the missing
  [`hacs.json` manifest (#1067)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1067).
  Thanks also for the [unconfirmed eBird reports request (#1173)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1173), with a retest that found the Fox Sparrow
  subspecies case and follow-ups on notable-report markings, the [Home Assistant sensor limit report (#1187)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1187) and [Visits Today sensor suggestion (#1201)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1201), which led to `last_seen` in the daily
  summary and the dedicated Visits Today sensor, and the [back gesture request (#1172)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1172) and [new-species review burst report (#1270)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1270), both implemented in v2.27.0 and kept open for retesting.
- [@giulianob](https://github.com/giulianob)
  Thanks for the [range filter request (#696)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/696),
  the [early identification request (#743)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/743)
  and the [multiple-model proposal (#804)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/804). Snapshot-vs-video disagreement shipped in v2.26.0 and on-demand second-opinion model checks shipped in v2.27.0; the issue stays open for further multi-model work.
- [@Blorti](https://github.com/Blorti)
  Thanks for the [request to show confirmed species on the Dashboard (#791)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/791),
  the follow-up for the [Explorer (#918)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/918) and the
  report that [Small and Medium Birds would not activate (#919)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/919).
- [@miroslawkluz](https://github.com/miroslawkluz)
  Thanks for the [report and numbers on the Needs your call undercount (#917)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/917),
  and for retesting the fix on v2.23.1.
  Thanks also for the [Today request (#1097)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1097), with a retest that caught Explorer counts
  ignoring the period, the [earlier-visits link report (#1098)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1098), the
  [Owner confirmed filter request (#1099)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1099), confirmed on the development image, and the
  [renamed BirdNET-Go source report (#1111)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1111), with the stream id clue and a retest.
  Thanks also for the [missing visit report (#1155)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1155), the [request to see captures beside visits (#1152)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1152),
  and for offering the [Polish translation (#1153)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1153), which the new translation guide was written for.
  Thanks also for confirming the Explorer's visits and captures count on the development image.
  Thanks also for the [refill on an empty day report (#1174)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1174) and the [Undo request (#1179)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1179).
  Thanks also for suggesting remembered time ranges ([#1263](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1263), [#1313](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1313)), [custom date ranges on Leaderboard and Audio history (#1305)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1305), [camera offline connection alerts (#1276)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1276), [Captures over time tooltip totals (#1285)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1285), [second-opinion attribution in the record footer (#1290)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1290), and [changing a bird's common name from anywhere (#1326)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1326).
- [@zobe123](https://github.com/zobe123)
  Thanks for the [report that the Species page failed when two birds shared a German name (#938)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/938),
  with the exact taxa, the browser error and a working workaround.
  Thanks also for the [light level request (#945)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/945),
  which set out how it should behave, the
  [feeder refill idea (#946)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/946) (recording refills by hand or over MQTT shipped in v2.26.0), and the [shared Frigate event availability check pull request (#1221)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/pull/1221).
- [@darkslen1](https://github.com/darkslen1)
  Thanks for the [visit gap request (#1044)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1044),
  explained with a busy feeder's numbers and a working stopgap, for the
  [species picker duplicates fix (#1043)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/pull/1043),
  for reporting the [BirdNET-Go audio hide error (#1075)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1075),
  and for reporting the [guest vs. owner Unresolved count difference (#1086)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1086).
  Thanks also for the [hidden GPU meter report and retest (#1088)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1088), the
  [As Frigate recorded it removal report (#1093)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1093), the
  [falling Dashboard counts report and Today retest (#1096)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1096), the
  [photo removal (#1107)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1107) and [Leaderboard thumbnail (#1108)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1108) reports, both
  confirmed on the development image, and the
  [missing owner-confirmed photos report (#1109)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1109), which stays open until a retest
  confirms the fix.
  Thanks also for the [photo checkmark report (#1131)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1131), confirmed on the development
  image, and the [bird names that kept the old language report (#1132)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1132), retested on the
  development image.
  Thanks also for the [Block this species report (#1146)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1146), with two rounds of retests that found the
  older blocked captures and the Species count difference, the [All time captures report (#1148)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1148),
  confirmed on the development image, and the [heard-only names report (#1160)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1160), traced to its cause.
  Thanks also for tracing the Audio history search reports ([#1162](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1162), [#1164](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1164), [#1167](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1167)), the
  [blocked species language report (#1165)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1165) and the [made-up scientific name report (#1166)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1166).
  Thanks also for the [Explorer history-duration report (#1133)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1133), the [Captures over time report (#1176)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1176), the [species picker proposal (#1175)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1175),
  the [skip order proposal (#1183)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1183), the [Dashboard heading proposal (#1184)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1184), the
  [wall photograph report (#1185)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1185), the [Audio history refresh report (#1186)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1186),
  the [video backlog report (#1213)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1213), and the [detection model provenance report (#1216)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1216), each traced to its cause.
  Thanks also for the [floating footer (#1228)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1228) and [stuck photo copy (#1233)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1233) reports, each retested until the whole fault was found, the
  [blocked update check report (#1248)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1248) with its network diagnosis, and the [early video lookup (#1243)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1243), [video from a record (#1241)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1241),
  [Needs your call conflict (#1232)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1232), [skip count (#1234)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1234), [name language (#1230)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1230) and [Health scroll (#1229)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1229) reports.
  Thanks also for the [free disk space meter (#1244)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/pull/1244), [nginx revalidation upload size (#1286)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/pull/1286), and [plain-HTTP profile check (#1287)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/pull/1287) pull requests, and for reporting and diagnosing issues across Health and diagnostics ([#1252](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1252), [#1253](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1253), [#1255](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1255), [#1291](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1291), [#1292](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1292), [#1293](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1293), [#1355](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1355)), GPU recovery and shutdown stability ([#1260](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1260), [#1282](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1282), [#1283](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1283), [#1284](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1284), [#1298](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1298), [#1306](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1306)), language and job progress ([#1256](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1256), [#1288](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1288), [#1289](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1289), [#1302](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1302), [#1319](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1319), [#1320](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1320), [#1321](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1321), [#1328](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1328)), and guest privacy and everyday controls ([#1257](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1257), [#1309](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1309), [#1312](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1312), [#1354](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1354), [#1357](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1357), [#1358](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1358), [#1371](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1371)).
- [@twig123](https://github.com/twig123)
  Thanks for the [GTX 10-series report (#1242)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/1242), which named the cuDNN version that works, and for confirming
  the fix on a GTX 1080 Ti.
  Thanks also for the [database, worker IPC, and read-caching performance pull request (#1346)](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/pull/1346) (landed in [#1348](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/pull/1348)), covering detections and audio indexes, raw RGB worker transport, unchanged-sidecar skipping, and coalesced Dashboard and review reads.
