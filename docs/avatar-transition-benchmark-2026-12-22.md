# Avatar transition benchmark

Headless Windows release build. Each state was tested twice per mode using the production WebM open and cache preparation code. The baseline additionally loads, premultiplies and resizes the former PNG fallback. Neither mode includes layered-window presentation. CPU and peak working set are sampled across the test process and FFmpeg children at 5 ms intervals. CPU seconds include both passes. Short-lived processes and sampling may undercount CPU or peak memory. Filesystem caches were not flushed, so first pass is process-cold and repeat is a fresh decode with potentially warm file caches.

| State | Baseline first/repeat ms | Direct first/repeat ms | CPU seconds baseline/direct | Peak MiB baseline/direct |
|---|---:|---:|---:|---:|
| idle | 2929/2925 | 2883/2838 | 22.77/20.34 | 197.8/197.7 |
| listening | 1357/1371 | 1328/1331 | 7.77/8.05 | 121.1/121.1 |
| thinking | 2812/2845 | 2814/2797 | 19.11/20.44 | 195.5/195.7 |
| searching_vault | 1389/1381 | 1356/1318 | 8.25/8.55 | 119.5/120.5 |
| reading | 735/753 | 718/693 | 4.95/4.84 | 90.7/90.3 |
| cross_referencing | 1441/1407 | 1391/1378 | 8.41/9.12 | 121.5/121.5 |
| loading_model | 710/722 | 721/692 | 4.81/5.12 | 90.8/90.5 |
| working | 2141/2136 | 2091/2069 | 14.92/13.75 | 150.6/148.8 |
| speaking | 746/751 | 719/709 | 4.42/5.61 | 91.0/90.3 |
| waiting | 1260/1264 | 1240/1230 | 7.61/8.95 | 119.0/120.5 |
| success | 690/691 | 670/660 | 4.47/4.33 | 92.1/92.2 |
| warning | 2063/2021 | 2011/2003 | 13.92/12.25 | 148.8/148.5 |
| confused | 1452/1442 | 1430/1406 | 10.22/9.41 | 121.5/121.3 |
| recovering | 1261/1251 | 1222/1231 | 7.95/8.52 | 120.5/120.9 |
| error | 713/752 | 692/697 | 4.66/4.72 | 90.9/90.7 |
| offline | 1315/1189 | 1178/1174 | 8.11/9.16 | 118.2/119.6 |

Median first/repeat across states was 1336/1318 ms for baseline and 1284/1275 ms for direct. Total sampled CPU was 152.34/153.16 seconds. These measurements do not establish a reliable CPU improvement. Full variant cache preparation still occurs before the first frame, and no persistent cache or warming was added.

Run `python scripts/benchmark-avatar-transitions.py --output <path>` with Cargo, FFmpeg and psutil available. Live Windows flicker acceptance remains outstanding. The release host was built but the running executable was locked during installation.
