#ifndef CM_OBJECTS_H
#define CM_OBJECTS_H

#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>

/* Startup values for one emulated ClimateMaster heat pump. Every field maps to
 * a register in Controller's climate_master_hp_manager.POINT_MAP; nothing here is
 * invented. Temperatures and deadbands are degF, matching
 * src/models/climate_master_hp.py. */
typedef struct {
    double cl_setpoint;        /* analog-value,3 command; seeds analog-value,1 */
    double ht_setpoint;        /* analog-value,5 command; seeds analog-value,2 */
    double cld;                /* analog-value,22 cooling differential, degF */
    double htd;                /* analog-value,23 heating differential, degF */
    double lwt_source;         /* analog-value,36 leaving water temp, source coil */
    double lwt_load;           /* analog-value,34 leaving water temp, load coil */
    double pulse_signal_value; /* analog-value,6 last fault code on CXM2/DXM2.5 */
    bool mc_switch;            /* binary-value,7  ON = Cooling, OFF = Heating */
    bool cc_mode;              /* binary-value,9  cooling stage enable */
    bool hc_mode;              /* binary-value,10 heating stage enable */
    bool emergency_shutdown;   /* binary-value,8  forces both compressors off */
    bool test_mode;            /* binary-value,29 hands compressors to the manuals */
    bool rv_manual;            /* binary-value,25 */
    bool c1_manual;            /* binary-value,26 */
    bool c2_manual;            /* binary-value,27 */
} CMConfig;

void cm_config_defaults(CMConfig *config);
bool cm_objects_init(const CMConfig *config, uint32_t device_id, const char *name);
void cm_tick(double seconds);
void cm_print_status(void);
void cm_print_snapshot(void);

/* Web-pipe edits. Field names are the Controller point keys (see cm_objects.c). */
bool cm_set_simulation(const char *field, double value);

#endif
