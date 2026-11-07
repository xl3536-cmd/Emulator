/* ClimateMaster heat pump emulator matched to Controller's
 * src/managers/climate_master_hp_manager.py POINT_MAP.
 *
 * Object types follow that map exactly: analog-value, binary-value and
 * binary-output. They deliberately do NOT match the Grundfos profile, which
 * uses analog-input / multi-state objects -- the two devices share a trunk,
 * not an object model.
 *
 * The vendored stack keeps analog-value and binary-value objects in an
 * OS_Keylist keyed by instance, so the module/program alarms at instances
 * 4000000..4000006 cost one list entry each, not a four-million-slot array. */
#include "cm_objects.h"
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "bacnet/bacapp.h"
#include "bacnet/bacdcode.h"
#include "bacnet/basic/object/device.h"
#include "bacnet/basic/object/av.h"
#include "bacnet/basic/object/bv.h"
#include "bacnet/basic/object/bo.h"
#include "bacnet/basic/object/netport.h"

static CMConfig settings;
static double c1_runtime_s, c2_runtime_s;
static bool local_write;

/* ---------------------------------------------------------------------------
 * Point table -- a transcription of Controller's POINT_MAP. `writable` means Controller
 * issues WriteProperty against it; everything else answers reads only, exactly
 * as the real controller's status registers do.
 * ------------------------------------------------------------------------- */
typedef enum { AV, BV, BO } CMKind;

typedef struct {
    const char *key;
    CMKind kind;
    uint32_t instance;
    const char *name;
    bool writable;
} CMPoint;

static const CMPoint points[] = {
    /* Compressor / reversing-valve status -- binary-OUTPUT per the mechanical
     * engineer's authoritative register table, not binary-value. Controller reads
     * these; it never writes them. */
    {"c1_status", BO, 2, "Compressor1Status", false},
    {"c2_status", BO, 3, "Compressor2Status", false},
    {"rv_status", BO, 4, "ReversingValveStatus", false},

    /* Operator command registers. */
    {"mc_switch", BV, 7, "MCSwitch", true},
    {"emergency_shutdown", BV, 8, "EmergencyShutdown", true},
    {"cc_mode", BV, 9, "CoolingCallMode", true},
    {"hc_mode", BV, 10, "HeatingCallMode", true},
    {"system_reset", BV, 4, "SystemReset", true},
    {"fault_count_reset", BV, 22, "FaultCountReset", true},
    {"test_mode", BV, 29, "TestMode", true},
    {"rv_manual", BV, 25, "ReversingValveManual", true},
    {"c1_manual", BV, 26, "Compressor1Manual", true},
    {"c2_manual", BV, 27, "Compressor2Manual", true},

    /* Alarms -- read-only status. */
    {"alarm_state", BV, 1, "AlarmState", false},
    {"lockout_alarm", BV, 21, "LockoutAlarm", false},
    {"c1_cycle_alarm", BV, 23, "Compressor1CycleAlarm", false},
    {"c2_cycle_alarm", BV, 24, "Compressor2CycleAlarm", false},
    {"module_halted_program", BV, 4000000, "ModuleHaltedProgram", false},
    {"all_programs_stopped_alarm", BV, 4000001, "AllProgramsStopped", false},
    {"duplicate_address_alarm", BV, 4000002, "DuplicateAddress", false},
    {"locked_io_alarm", BV, 4000003, "LockedIO", false},
    {"control_program_alarm", BV, 4000004, "ControlProgramAlarm", false},
    {"program_stopped_alarm", BV, 4000005, "ProgramStopped", false},
    {"excessive_cov_alarm", BV, 4000006, "ExcessiveCOV", false},

    /* Setpoints. The "actual" pair is occupancy-adjusted and read-only; the
     * command pair is what Controller writes AND reads back to verify, because the
     * MPC firmware may clamp the actual value independently. */
    {"actual_cl_setpoint", AV, 1, "ActualCoolingSetpoint", false},
    {"actual_ht_setpoint", AV, 2, "ActualHeatingSetpoint", false},
    {"cl_setpoint_command", AV, 3, "CoolingSetpointCommand", true},
    {"ht_setpoint_command", AV, 5, "HeatingSetpointCommand", true},
    {"pulse_signal_value", AV, 6, "PulseSignalValue", false},
    {"cld", AV, 22, "CoolingDifferential", true},
    {"htd", AV, 23, "HeatingDifferential", true},

    /* Leaving water temperatures. analog-value,34 is LWT Load; analog-value,35
     * is a distinct "EWT Load Status" point and is deliberately absent. */
    {"lwt_load", AV, 34, "LeavingWaterTempLoad", false},
    {"lwt_source", AV, 36, "LeavingWaterTempSource", false},

    /* Fault and cycle counters. */
    {"hp_fault_counter", AV, 11, "HighPressureFaults", false},
    {"lp_fault_counter", AV, 12, "LowPressureFaults", false},
    {"lt1_fault_counter", AV, 13, "LowTemp1Faults", false},
    {"lt2_fault_counter", AV, 14, "LowTemp2Faults", false},
    {"co_fault_counter", AV, 15, "CondensateFaults", false},
    {"ouv_fault_counter", AV, 16, "OverUnderVoltageFaults", false},
    {"ups_fault_counter", AV, 17, "UnitPerformanceFaults", false},
    {"swapped_lt_fault_counter", AV, 18, "SwappedLowTempFaults", false},
    {"c1_cycle_counter", AV, 19, "Compressor1Cycles", false},
    {"c2_cycle_counter", AV, 20, "Compressor2Cycles", false},
};

#define POINT_COUNT (sizeof(points) / sizeof(points[0]))

static const CMPoint *find_point(const char *key)
{
    for (size_t i = 0; i < POINT_COUNT; ++i) {
        if (strcmp(points[i].key, key) == 0) return &points[i];
    }
    return NULL;
}

/* Degrees Fahrenheit everywhere a temperature appears -- Controller's model
 * documents every setpoint, deadband and LWT reading in degF. */
static BACNET_ENGINEERING_UNITS point_units(const CMPoint *point)
{
    if (point->kind != AV) return UNITS_NO_UNITS;
    switch (point->instance) {
        case 1: case 2: case 3: case 5: case 22: case 23: case 34: case 36:
            return UNITS_DEGREES_FAHRENHEIT;
        default:
            return UNITS_NO_UNITS;   /* counters and the pulse fault code */
    }
}

/* --------------------------------------------------------------------------
 * Value helpers
 * ------------------------------------------------------------------------ */

static double read_av(uint32_t instance)
{
    return (double)Analog_Value_Present_Value(instance);
}

static void write_av(uint32_t instance, double value)
{
    local_write = true;
    Analog_Value_Present_Value_Set(instance, (float)value, BACNET_NO_PRIORITY);
    local_write = false;
}

static bool read_bv(uint32_t instance)
{
    return Binary_Value_Present_Value(instance) == BINARY_ACTIVE;
}

static void write_bv(uint32_t instance, bool on)
{
    local_write = true;
    Binary_Value_Present_Value_Set(instance, on ? BINARY_ACTIVE : BINARY_INACTIVE);
    local_write = false;
}

static void write_bo(uint32_t instance, bool on)
{
    local_write = true;
    Binary_Output_Present_Value_Set(instance, on ? BINARY_ACTIVE : BINARY_INACTIVE, 16);
    local_write = false;
}

/* Every accepted controller write, including repeats. Card edits are excluded
 * so the scheduler's command evidence stays controller-only -- same contract
 * as the Grundfos worker's print_write(). */
static void print_write(const BACNET_WRITE_PROPERTY_DATA *wp,
    const BACNET_APPLICATION_DATA_VALUE *value)
{
    if (local_write) return;
    printf("WRITE {\"type\":%u,\"instance\":%u,\"priority\":%u,\"value\":",
        (unsigned)wp->object_type, (unsigned)wp->object_instance, wp->priority);
    if (value->tag == BACNET_APPLICATION_TAG_NULL) printf("null");
    else if (value->tag == BACNET_APPLICATION_TAG_REAL) printf("%.9g", (double)value->type.Real);
    else if (value->tag == BACNET_APPLICATION_TAG_ENUMERATED) printf("%u", (unsigned)value->type.Enumerated);
    else printf("%u", (unsigned)value->type.Unsigned_Int);
    puts("}");
    fflush(stdout);
}

static bool fail(BACNET_WRITE_PROPERTY_DATA *wp, BACNET_ERROR_CODE code)
{
    wp->error_class = ERROR_CLASS_PROPERTY;
    wp->error_code = code;
    return false;
}

static bool read_only(BACNET_WRITE_PROPERTY_DATA *wp)
{
    return fail(wp, ERROR_CODE_WRITE_ACCESS_DENIED);
}

static bool point_writable(CMKind kind, uint32_t instance)
{
    for (size_t i = 0; i < POINT_COUNT; ++i) {
        if (points[i].kind == kind && points[i].instance == instance)
            return points[i].writable;
    }
    return false;
}

/* --------------------------------------------------------------------------
 * Behaviour
 *
 * Deliberately simple and declared as such: the point of this emulator is that
 * Controller can read and write every register it knows, not that the thermodynamics
 * are real. Compressor staging follows the operator commands; nothing here
 * models refrigerant.
 * ------------------------------------------------------------------------ */
static void update_state(void)
{
    bool cooling = read_bv(7);              /* mc_switch: ON = Cooling */
    bool shutdown = read_bv(8);
    bool test = read_bv(29);

    /* Reversing valve follows the mode call, or its manual in test mode. */
    bool rv = test ? read_bv(25) : cooling;

    bool c1, c2;
    if (shutdown) {
        c1 = c2 = false;
    } else if (test) {
        c1 = read_bv(26);
        c2 = read_bv(27);
    } else {
        /* Stage on the active call, within the matching deadband. A second
         * stage only engages once the error exceeds the deadband again. */
        double lwt = read_av(34);
        double error = cooling ? lwt - read_av(1) : read_av(2) - lwt;
        double band = cooling ? read_av(22) : read_av(23);
        bool call = cooling ? read_bv(9) : read_bv(10);
        if (band < 0.1) band = 0.1;
        c1 = call && error > 0;
        c2 = call && error > band;
    }

    write_bo(2, c1);
    write_bo(3, c2);
    write_bo(4, rv);

    /* Alarm state is the roll-up Controller reads; lockout is operator-visible and
     * set only through the card, never derived. */
    write_bv(1, shutdown || read_bv(21));
}

void cm_tick(double seconds)
{
    bool c1 = Binary_Output_Present_Value(2) == BINARY_ACTIVE;
    bool c2 = Binary_Output_Present_Value(3) == BINARY_ACTIVE;
    if (c1) c1_runtime_s += seconds;
    if (c2) c2_runtime_s += seconds;
    update_state();
}

/* --------------------------------------------------------------------------
 * WriteProperty
 * ------------------------------------------------------------------------ */
static bool write_point(BACNET_WRITE_PROPERTY_DATA *wp)
{
    BACNET_APPLICATION_DATA_VALUE value = {0};
    bool ok;
    CMKind kind;

    switch (wp->object_type) {
        case OBJECT_ANALOG_VALUE: kind = AV; break;
        case OBJECT_BINARY_VALUE: kind = BV; break;
        case OBJECT_BINARY_OUTPUT: kind = BO; break;
        default: return fail(wp, ERROR_CODE_WRITE_ACCESS_DENIED);
    }
    if (!point_writable(kind, wp->object_instance))
        return fail(wp, ERROR_CODE_WRITE_ACCESS_DENIED);

    if (bacapp_decode_application_data(wp->application_data,
            (unsigned)wp->application_data_len, &value) < 0) {
        return fail(wp, ERROR_CODE_INVALID_DATA_TYPE);
    }

    switch (kind) {
        case AV: ok = Analog_Value_Write_Property(wp); break;
        case BV: ok = Binary_Value_Write_Property(wp); break;
        case BO: ok = Binary_Output_Write_Property(wp); break;
        default: return fail(wp, ERROR_CODE_WRITE_ACCESS_DENIED);
    }
    if (!ok) return ok;

    print_write(wp, &value);

    /* The command setpoints drive the occupancy-adjusted "actual" pair. Real
     * MPC firmware can clamp the actual independently; this emulator mirrors
     * it 1:1, which is the behaviour Controller's write-verify assumes when it
     * re-reads the COMMAND register rather than the actual. */
    if (kind == AV && wp->object_instance == 3) write_av(1, read_av(3));
    if (kind == AV && wp->object_instance == 5) write_av(2, read_av(5));

    /* Momentary commands: act, then self-clear so the next write is visible. */
    if (kind == BV && wp->object_instance == 22 && read_bv(22)) {
        for (size_t i = 0; i < POINT_COUNT; ++i) {
            if (points[i].kind == AV && points[i].instance >= 11 && points[i].instance <= 20)
                write_av(points[i].instance, 0);
        }
        write_bv(22, false);
    }
    if (kind == BV && wp->object_instance == 4 && read_bv(4)) {
        write_bv(21, false);          /* clear lockout */
        write_bv(4, false);
    }

    update_state();
    cm_print_status();
    return ok;
}

#define ENTRY(kind, prefix, writer) { \
    .Object_Type = kind, .Object_Init = prefix##_Init, .Object_Count = prefix##_Count, \
    .Object_Index_To_Instance = prefix##_Index_To_Instance, \
    .Object_Valid_Instance = prefix##_Valid_Instance, .Object_Name = prefix##_Object_Name, \
    .Object_Read_Property = prefix##_Read_Property, .Object_Write_Property = writer, \
    .Object_RPM_List = prefix##_Property_Lists }

static object_functions_t object_table[] = {
    { .Object_Type = OBJECT_DEVICE, .Object_Count = Device_Count,
      .Object_Index_To_Instance = Device_Index_To_Instance,
      .Object_Valid_Instance = Device_Valid_Object_Instance_Number,
      .Object_Name = Device_Object_Name, .Object_Read_Property = Device_Read_Property_Local,
      .Object_Write_Property = read_only, .Object_RPM_List = Device_Property_Lists },
    ENTRY(OBJECT_ANALOG_VALUE, Analog_Value, write_point),
    ENTRY(OBJECT_BINARY_VALUE, Binary_Value, write_point),
    ENTRY(OBJECT_BINARY_OUTPUT, Binary_Output, write_point),
    ENTRY(OBJECT_NETWORK_PORT, Network_Port, read_only),
    { .Object_Type = MAX_BACNET_OBJECT_TYPE }
};

void cm_config_defaults(CMConfig *c)
{
    *c = (CMConfig){
        .cl_setpoint = 45, .ht_setpoint = 110, .cld = 4, .htd = 4,
        .lwt_source = 50, .lwt_load = 48, .pulse_signal_value = 0,
        .mc_switch = false, .cc_mode = false, .hc_mode = false,
        .emergency_shutdown = false, .test_mode = false,
        .rv_manual = false, .c1_manual = false, .c2_manual = false,
    };
}

bool cm_objects_init(const CMConfig *c, uint32_t device_id, const char *name)
{
    if (!isfinite(c->cl_setpoint) || !isfinite(c->ht_setpoint) ||
        !isfinite(c->cld) || !isfinite(c->htd) ||
        !isfinite(c->lwt_source) || !isfinite(c->lwt_load) ||
        c->cld < 0 || c->htd < 0) return false;
    settings = *c;
    c1_runtime_s = c2_runtime_s = 0;
    local_write = false;

    Device_Init(object_table);
    Device_Set_Object_Instance_Number(device_id);
    if (!Device_Object_Name_ANSI_Init(name)) return false;
    Device_Set_Vendor_Identifier(130);
    Device_Set_Vendor_Name("ClimateMaster", strlen("ClimateMaster"));
    Device_Set_Model_Name("Tranquility MPC emulator", strlen("Tranquility MPC emulator"));
    Device_Set_Description("Simulated heat pump; Controller register-compatibility profile",
        strlen("Simulated heat pump; Controller register-compatibility profile"));
    Device_Set_Application_Software_Version("cm-emulator-1", 13);

    for (size_t i = 0; i < POINT_COUNT; ++i) {
        const CMPoint *point = &points[i];
        switch (point->kind) {
            case AV:
                if (Analog_Value_Create(point->instance) != point->instance) return false;
                Analog_Value_Name_Set(point->instance, point->name);
                Analog_Value_Units_Set(point->instance, point_units(point));
                break;
            case BV:
                if (Binary_Value_Create(point->instance) != point->instance) return false;
                Binary_Value_Name_Set(point->instance, point->name);
                break;
            case BO:
                if (Binary_Output_Create(point->instance) != point->instance) return false;
                Binary_Output_Name_Set(point->instance, point->name);
                break;
        }
    }

    write_av(1, c->cl_setpoint);
    write_av(2, c->ht_setpoint);
    write_av(3, c->cl_setpoint);
    write_av(5, c->ht_setpoint);
    write_av(6, c->pulse_signal_value);
    write_av(22, c->cld);
    write_av(23, c->htd);
    write_av(34, c->lwt_load);
    write_av(36, c->lwt_source);
    write_bv(7, c->mc_switch);
    write_bv(8, c->emergency_shutdown);
    write_bv(9, c->cc_mode);
    write_bv(10, c->hc_mode);
    write_bv(25, c->rv_manual);
    write_bv(26, c->c1_manual);
    write_bv(27, c->c2_manual);
    write_bv(29, c->test_mode);

    update_state();
    return true;
}

/* --------------------------------------------------------------------------
 * Web-pipe edits (card controls). Addressed by Controller point key so the card and
 * the controller are provably talking about the same register.
 * ------------------------------------------------------------------------ */
bool cm_set_simulation(const char *field, double value)
{
    const CMPoint *point = find_point(field);
    if (!point || !isfinite(value)) return false;
    switch (point->kind) {
        case AV:
            write_av(point->instance, value);
            /* Keep the actual/command pair coherent however it was reached. */
            if (point->instance == 3) write_av(1, value);
            if (point->instance == 5) write_av(2, value);
            if (point->instance == 1) write_av(3, value);
            if (point->instance == 2) write_av(5, value);
            break;
        case BV:
            if (value != 0 && value != 1) return false;
            write_bv(point->instance, value != 0);
            break;
        case BO:
            /* Status outputs are derived; the card cannot pin them. */
            return false;
    }
    update_state();
    return true;
}

/* --------------------------------------------------------------------------
 * Reporting
 * ------------------------------------------------------------------------ */
void cm_print_status(void)
{
    printf("Heat pump: mode=%s c1=%s c2=%s rv=%s cl=%.6g ht=%.6g lwt_load=%.6g\n",
        read_bv(7) ? "cooling" : "heating",
        Binary_Output_Present_Value(2) == BINARY_ACTIVE ? "on" : "off",
        Binary_Output_Present_Value(3) == BINARY_ACTIVE ? "on" : "off",
        Binary_Output_Present_Value(4) == BINARY_ACTIVE ? "cooling" : "heating",
        read_av(1), read_av(2), read_av(34));
    fflush(stdout);
}

void cm_print_snapshot(void)
{
    printf("STATE {\"mc_switch\":%u,\"c1_status\":%u,\"c2_status\":%u,\"rv_status\":%u,"
        "\"actual_cl_setpoint\":%.6g,\"actual_ht_setpoint\":%.6g,"
        "\"lwt_source\":%.6g,\"lwt_load\":%.6g,\"alarm_state\":%u,"
        "\"emergency_shutdown\":%u,\"test_mode\":%u,"
        "\"c1_runtime_h\":%.6g,\"c2_runtime_h\":%.6g}\n",
        (unsigned)read_bv(7),
        (unsigned)(Binary_Output_Present_Value(2) == BINARY_ACTIVE),
        (unsigned)(Binary_Output_Present_Value(3) == BINARY_ACTIVE),
        (unsigned)(Binary_Output_Present_Value(4) == BINARY_ACTIVE),
        read_av(1), read_av(2), read_av(36), read_av(34),
        (unsigned)read_bv(1), (unsigned)read_bv(8), (unsigned)read_bv(29),
        c1_runtime_s / 3600.0, c2_runtime_s / 3600.0);

    printf("OBJECTS {");
    for (size_t i = 0; i < POINT_COUNT; ++i) {
        const CMPoint *point = &points[i];
        const char *type = point->kind == AV ? "analogValue"
                         : point->kind == BV ? "binaryValue" : "binaryOutput";
        if (point->kind == AV) {
            printf("%s\"%s,%u\":%.9g", i ? "," : "", type, point->instance,
                read_av(point->instance));
        } else if (point->kind == BV) {
            printf("%s\"%s,%u\":%u", i ? "," : "", type, point->instance,
                (unsigned)read_bv(point->instance));
        } else {
            printf("%s\"%s,%u\":%u", i ? "," : "", type, point->instance,
                (unsigned)(Binary_Output_Present_Value(point->instance) == BINARY_ACTIVE));
        }
    }
    puts("}");

    printf("SIMULATION {\"cl_setpoint\":%.9g,\"ht_setpoint\":%.9g,\"cld\":%.9g,"
        "\"htd\":%.9g,\"lwt_source\":%.9g,\"lwt_load\":%.9g}\n",
        read_av(3), read_av(5), read_av(22), read_av(23), read_av(36), read_av(34));
    fflush(stdout);
}
