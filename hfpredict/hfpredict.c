/* SPDX-License-Identifier: GPL-3.0-or-later OR MIT */
/* Shortwave predictions for the Dashboard, by the ITU's own method (Recommendations P.533 and P.372; the code in
 * itu/ is theirs, see itu/NOTICE.txt). Reads questions, one per line:
 *
 *   month sunspots  lat lon  lat lon  watts gain bandwidth snr noise  hours(24 x 0/1)  MHz MHz ...
 *
 * month 1-12; from the first place to the second; gain of both antennas in dBi; snr in dB in that bandwidth (Hz);
 * noise: 0 city, 1 residential, 2 rural, 3 quiet rural. For every hour (UTC, 0 = the hour up to 01:00) and frequency:
 *
 *   hour MHz  chance(%) snr(dB)  muf muf90 muf10  foF2(at the middle)  elevation(deg)
 *
 * and an empty line after the last, or a line starting with "error". */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "Common.h"
#include "P533.h"

int ReadFamDud(struct NoiseParams *noiseP, const char *DataFilePath, int month);

#define RAD (3.14159265358979323846 / 180.0)

int main(int argc, char **argv) {
    static struct PathData p;
    char dir[256], line[4096], hours[32];
    int loaded = -1;
    if (argc != 2 || strlen(argv[1]) > 200) {
        fprintf(stderr, "usage: hfpredict DATA_DIRECTORY/\n");
        return 2;
    }
    strcpy(dir, argv[1]);
    if (AllocatePathMemory(&p) != RTN_ALLOCATEP533OK || ReadP1239(&p, dir) != RTN_READP1239OK) {
        printf("error: no data in %s\n", dir);
        return 1;
    }
    IsotropicPattern(&p.A_tx, 0.0, TRUE);
    IsotropicPattern(&p.A_rx, 0.0, TRUE);
    while (fgets(line, sizeof line, stdin)) {
        int month, ssn, used = 0;
        double a, b, c, d, watts, gain, bw, snr, noise, last = 1e9;
        if (sscanf(line, "%d %d %lf %lf %lf %lf %lf %lf %lf %lf %lf %24s%n", &month, &ssn, &a, &b, &c, &d, &watts, &gain,
                   &bw, &snr, &noise, hours, &used) != 12 || strlen(hours) != 24 || month < 1 || month > 12 || watts <= 0) {
            printf("error: don't understand the question\n\n");
            fflush(stdout);
            continue;
        }
        if (month != loaded) {
            if (ReadIonParametersBin(month - 1, p.foF2, p.M3kF2, dir, TRUE) != RTN_READIONPARAOK
                || ReadFamDud(&p.noiseP, dir, month - 1) != RTN_READFAMDUDOK) {
                printf("error: no data for month %d\n\n", month);
                fflush(stdout);
                continue;
            }
            loaded = month;
        }
        if (gain != last) {
            for (int i = 0; i < 360; i++)
                for (int j = 0; j < 91; j++)
                    p.A_tx.pattern[0][i][j] = p.A_rx.pattern[0][i][j] = gain;
            last = gain;
        }
        for (int hour = 0; hour < 24; hour++) {
            const char *at = line + used;
            double mhz;
            int n;
            if (hours[hour] != '1')
                continue;
            while (sscanf(at, "%lf%n", &mhz, &n) == 1) {
                at += n;
                p.year = 2026;
                p.month = month - 1;
                p.hour = hour;
                p.SSN = ssn < 1 ? 1 : ssn > MAXSSN ? MAXSSN : ssn;
                p.Modulation = ANALOG;
                p.SorL = SHORTPATH;
                p.frequency = mhz;
                p.BW = bw;
                p.txpower = 10 * log10(watts / 1000);
                p.SNRXXp = 50;
                p.SNRr = snr;
                p.noiseP.ManMadeNoise = noise;
                p.L_tx.lat = a * RAD, p.L_tx.lng = b * RAD, p.L_rx.lat = c * RAD, p.L_rx.lng = d * RAD;
                n = P533(&p);
                if (n != RTN_P533OK) {
                    printf("error: %d at %d UTC, %.3f MHz\n", n, hour, mhz);
                    continue;
                }
                /* The method limits how much weaker a signal gets above the highest usable frequency, so very sensitive
                 * modes would seem to work in the skip zone. So: also how likely the ionosphere carries it at all.
                 * (Above 9000 km the method has its own limit for that, and no such probability.) */
                double open = p.distance > 9000 ? 1 : 0;
                for (int i = 0; p.distance <= 9000 && i < MAXF2MDS + MAXEMDS; i++) {
                    struct Mode *m = i < MAXF2MDS ? &p.Md_F2[i] : &p.Md_E[i - MAXF2MDS];
                    if (m->BMUF != 0 && m->Fprob > open)
                        open = m->Fprob;
                }
                p.BCR *= open;
                printf("%d %.3f %.1f %.1f %.2f %.2f %.2f %.2f %.1f\n", hour, mhz, p.BCR, p.SNR, p.BMUF, p.MUF90, p.MUF10,
                       p.CP[MP].foF2, p.DMptr && p.distance < 9000 ? p.DMptr->ele / RAD : p.ele / RAD);
            }
        }
        printf("\n");
        fflush(stdout);
    }
    return 0;
}
