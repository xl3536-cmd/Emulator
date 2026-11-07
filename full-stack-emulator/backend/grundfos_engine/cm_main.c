/* ClimateMaster heat pump worker. Mirrors main.c's structure and control pipe
 * so run_group.py can host pump_worker and cm_worker on one MS/TP trunk; only
 * the object model and the settable fields differ. */
#include "cm_objects.h"
#include <errno.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <unistd.h>
#include "bacnet/apdu.h"
#include "bacnet/dcc.h"
#include "bacnet/npdu.h"
#include "bacnet/basic/binding/address.h"
#include "bacnet/basic/services.h"
#include "bacnet/basic/sys/mstimer.h"
#include "bacnet/basic/tsm/tsm.h"
#include "bacnet/datalink/datalink.h"
#include "bacnet/datalink/dlenv.h"

static volatile sig_atomic_t keep_running = 1;
static void stop(int signal_number) { (void)signal_number; keep_running = 0; }

/* Only enabled by run_group.py --interactive. Read complete lines without ever
 * blocking the MS/TP loop on a partial pipe message. */
static void poll_controls(void)
{
    static bool eof = false, overflow = false;
    static char line[2048];
    static size_t used = 0;
    if (eof) return;
    fd_set ready;
    FD_ZERO(&ready);
    FD_SET(STDIN_FILENO, &ready);
    struct timeval timeout = {0, 0};
    if (select(STDIN_FILENO + 1, &ready, NULL, NULL, &timeout) <= 0) return;
    char chunk[256];
    ssize_t count = read(STDIN_FILENO, chunk, sizeof(chunk));
    if (count == 0) { eof = true; return; }
    if (count < 0) return;
    for (ssize_t i = 0; i < count; ++i) {
        char ch = chunk[i];
        if (ch == '\n') {
            line[used] = '\0';
            if (overflow) puts("ERROR control line too long");
            else if (strcmp(line, "status") == 0) cm_print_snapshot();
            else {
                char field[64], extra;
                double value;
                if (sscanf(line, "set %63s %lf %c", field, &value, &extra) != 2 ||
                    !cm_set_simulation(field, value)) {
                    puts("ERROR invalid simulation field or value");
                } else {
                    printf("APPLIED %s %.9g\n", field, value);
                    cm_print_snapshot();
                }
            }
            fflush(stdout);
            used = 0;
            overflow = false;
        } else if (ch != '\r') {
            if (used + 1 < sizeof(line)) line[used++] = ch;
            else overflow = true;
        }
    }
}

static double env_number(const char *name, double fallback, double min, double max)
{
    const char *text = getenv(name);
    char *end;
    if (!text) return fallback;
    errno = 0;
    double result = strtod(text, &end);
    if (errno || end == text || *end || !isfinite(result) || result < min || result > max) {
        fprintf(stderr, "Invalid %s: expected %g..%g\n", name, min, max);
        exit(2);
    }
    return result;
}

int main(int argc, char **argv)
{
    if (argc == 2 && strcmp(argv[1], "--transport") == 0) {
        puts("mstp-cm-worker-1");
        return 0;
    }
    if (argc != 1) {
        fprintf(stderr, "Run with python3 run_group.py --config devices.json\n");
        return 2;
    }
    CMConfig c;
    cm_config_defaults(&c);
    c.cl_setpoint = env_number("CM_CL_SETPOINT", c.cl_setpoint, -100, 300);
    c.ht_setpoint = env_number("CM_HT_SETPOINT", c.ht_setpoint, -100, 300);
    c.cld = env_number("CM_CLD", c.cld, 0, 100);
    c.htd = env_number("CM_HTD", c.htd, 0, 100);
    c.lwt_source = env_number("CM_LWT_SOURCE", c.lwt_source, -100, 300);
    c.lwt_load = env_number("CM_LWT_LOAD", c.lwt_load, -100, 300);
    c.pulse_signal_value = env_number("CM_PULSE_SIGNAL_VALUE", c.pulse_signal_value, 0, 65535);
    c.mc_switch = env_number("CM_MC_SWITCH", 0, 0, 1) != 0;
    c.cc_mode = env_number("CM_CC_MODE", 0, 0, 1) != 0;
    c.hc_mode = env_number("CM_HC_MODE", 0, 0, 1) != 0;
    c.emergency_shutdown = env_number("CM_EMERGENCY_SHUTDOWN", 0, 0, 1) != 0;
    c.test_mode = env_number("CM_TEST_MODE", 0, 0, 1) != 0;
    c.rv_manual = env_number("CM_RV_MANUAL", 0, 0, 1) != 0;
    c.c1_manual = env_number("CM_C1_MANUAL", 0, 0, 1) != 0;
    c.c2_manual = env_number("CM_C2_MANUAL", 0, 0, 1) != 0;
    uint32_t device_id = (uint32_t)env_number("CM_DEVICE_ID", 101034, 0, 4194302);
    const char *name = getenv("CM_NAME");
    if (!name) name = "ClimateMaster Heat Pump Emulator";
    if (!cm_objects_init(&c, device_id, name)) {
        fprintf(stderr, "Cannot initialize heat pump objects. Check settings and object name.\n");
        return 2;
    }
    address_init();
    apdu_set_unrecognized_service_handler_handler(handler_unrecognized_service);
    apdu_set_unconfirmed_handler(SERVICE_UNCONFIRMED_WHO_IS, handler_who_is);
    apdu_set_confirmed_handler(SERVICE_CONFIRMED_READ_PROPERTY, handler_read_property);
    apdu_set_confirmed_handler(SERVICE_CONFIRMED_READ_PROP_MULTIPLE, handler_read_property_multiple);
    apdu_set_confirmed_handler(SERVICE_CONFIRMED_WRITE_PROPERTY, handler_write_property);
    signal(SIGINT, stop);
    signal(SIGTERM, stop);
    dlenv_init();
    atexit(datalink_cleanup);
    printf("Heat pump ready: device=%u name=%s max_apdu=480 segmentation=none\n", device_id, name);
    cm_print_status();
    bool interactive = getenv("PUMP_GUI_CONTROL") != NULL;
    if (interactive) cm_print_snapshot();
    Send_I_Am(Handler_Transmit_Buffer);
    unsigned long last_tick = mstimer_now(), last_maintenance = last_tick;
    uint8_t buffer[MAX_MPDU];
    while (keep_running) {
        if (interactive) poll_controls();
        BACNET_ADDRESS source = {0};
        uint16_t length = datalink_receive(&source, buffer, sizeof(buffer), 20);
        unsigned long now = mstimer_now();
        unsigned long elapsed = now - last_tick;
        last_tick = now;
        cm_tick(elapsed / 1000.0);
        if (elapsed) tsm_timer_milliseconds((uint16_t)(elapsed > 65535 ? 65535 : elapsed));
        if (length) npdu_handler(&source, buffer, length);
        unsigned long seconds = (now - last_maintenance) / 1000;
        if (seconds) {
            last_maintenance += seconds * 1000;
            dcc_timer_seconds((unsigned)seconds);
            datalink_maintenance_timer((unsigned)seconds);
            dlenv_maintenance_timer((unsigned)seconds);
            if (interactive) cm_print_snapshot();
        }
    }
    puts("Heat pump emulator stopped.");
    return 0;
}
