import ctypes
import socket
import pprint

from Bot.jogadores import JOGADORES

pp = pprint.PrettyPrinter()


class Listener:
    def __init__(self, port=20777, adress="127.0.0.1", redirect=0, redirect_port=20777):
        self.port = port
        self.socket = socket.socket(family=socket.AF_INET, type=socket.SOCK_DGRAM)
        self.socket.bind(('', port))
        self.socket.setblocking(0)
        self.address = adress
        self.redirect = redirect
        self.redirect_port = redirect_port

    def reset(self):
        self.socket = socket.socket(family=socket.AF_INET, type=socket.SOCK_DGRAM)
        self.socket.bind(('', self.port))
        self.socket.setblocking(0)

    def get(self, packet=None):
        if packet is None:
            try:
                packet = self.socket.recv(2048)
                if self.redirect == 1:
                    self.socket.sendto(packet, (self.address, self.redirect_port))
            except ConnectionResetError: #Thrown when redirecting on a localhost port that is not ready to read the datas
                return None
            except:
                return None

        header = PacketHeader.from_buffer_copy(packet)
        return header, HEADER_FIELD_TO_PACKET_TYPE[header.m_packet_id].from_buffer_copy(packet)

    def close(self):
        self.socket.close()
    
    def __str__(self) -> str:
        return str(self.__dict__)
    
    def __repr__(self) -> str:
        return str(self.__dict__)


class PacketMixin(object):
    """A base set of helper methods for ctypes based packets"""

    def get_value(self, field):
        """Returns the field's value and formats the types value"""
        return self._format_type(getattr(self, field))

    def pack(self):
        """Packs the current data structure into a compressed binary

        Returns:
            (bytes):
                - The packed binary

        """
        return bytes(self)

    @classmethod
    def size(cls):
        return ctypes.sizeof(cls)

    @classmethod
    def unpack(cls, buffer):
        """Attempts to unpack the binary structure into a python structure

        Args:
            buffer (bytes):
                - The encoded buffer to decode

        """
        return cls.from_buffer_copy(buffer)

    def to_dict(self):
        """Returns a ``dict`` with key-values derived from _fields_"""
        return {k: self.get_value(k) for k, _ in self._fields_}

    def to_json(self):
        """Returns a ``str`` of sorted JSON derived from _fields_"""
        return str(self.to_dict())

    def _format_type(self, value):
        """A type helper to format values"""
        class_name = type(value).__name__

        if class_name == "float":
            return round(value, 3)

        if class_name == "bytes":
            return value.decode()

        '''if isinstance(value, ctypes.Array):
            return _format_array_type(value)'''

        if hasattr(value, "to_dict"):
            return value.to_dict()

        return value


class Packet(ctypes.LittleEndianStructure, PacketMixin):
    _pack_ = 1

    def __str__(self):
        return pp.pformat(self.to_dict())

    def __repr__(self):
        return pp.pformat(self.to_dict())


class PacketHeader(Packet):
    _fields_ = [
        ("m_packet_format", ctypes.c_uint16),  # 2021
        ("m_game_year", ctypes.c_uint8), #23
        ("m_game_major_version", ctypes.c_uint8),  # Game major version - "X.00"
        ("m_game_minor_version", ctypes.c_uint8),  # Game minor version - "1.XX"
        ("m_packet_version", ctypes.c_uint8),
        # Version of this packet type, all start from 1
        ("m_packet_id", ctypes.c_uint8),  # Identifier for the packet type, see below
        ("m_session_uid", ctypes.c_uint64),  # Unique identifier for the session
        ("m_session_time", ctypes.c_float),  # Session timestamp
        ("m_frame_identifier", ctypes.c_uint32),
        ("m_overall_frame_identifier", ctypes.c_uint32),
        # Identifier for the frame the data was retrieved on
        ("m_player_car_index", ctypes.c_uint8),  # Index of player's car in the array
        ("m_secondary_player_car_index", ctypes.c_uint8),
        # Index of secondary player's car in the array (splitscreen)
        # 255 if no second player
    ]


class CarMotionData(Packet):
    _fields_ = [
        ("m_world_position_x", ctypes.c_float),  # World space X position
        ("m_world_position_y", ctypes.c_float),  # World space Y position
        ("m_world_position_z", ctypes.c_float),  # World space Z position
        ("m_world_velocity_x", ctypes.c_float),  # Velocity in world space X
        ("m_world_velocity_y", ctypes.c_float),  # Velocity in world space Y
        ("m_world_velocity_z", ctypes.c_float),  # Velocity in world space Z
        ("m_world_forward_dir_x", ctypes.c_int16),  # World space forward X direction
        # (normalised)a
        ("m_world_forward_dir_y", ctypes.c_int16),
        # World space forward Y direction (normalised)
        ("m_world_forward_dir_z", ctypes.c_int16),
        # World space forward Z direction (normalised)
        ("m_world_right_dir_x", ctypes.c_int16),
        # World space right X direction (normalised)
        ("m_world_right_dir_y", ctypes.c_int16),
        # World space right Y direction (normalised)
        ("m_world_right_dir_z", ctypes.c_int16),
        # World space right Z direction (normalised)
        ("m_g_force_lateral", ctypes.c_float),  # Lateral G-Force component
        ("m_g_force_longitudinal", ctypes.c_float),  # Longitudinal G-Force component
        ("m_g_force_vertical", ctypes.c_float),  # Vertical G-Force component
        ("m_yaw", ctypes.c_float),  # Yaw angle in radians
        ("m_pitch", ctypes.c_float),  # Pitch angle in radians
        ("m_roll", ctypes.c_float),  # Roll angle in radians
    ]


class PacketMotionData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),  # Header
        ("m_car_motion_data", CarMotionData * 22),  # Data for all cars on track
    ]


class MarshalZone(Packet):
    _fields_ = [
        ("m_zone_start", ctypes.c_float),
        # Fraction (0..1) of way through the lap the marshal zone starts
        ("m_zone_flag", ctypes.c_int8),
        # -1 = invalid/unknown, 0 = none, 1 = green, 2 = blue, 3 = yellow, 4 = red
    ]


class WeatherForecastSample(Packet):
    _fields_ = [
        ("m_session_type", ctypes.c_uint8),
        # 0 = unknown, 1 = P1, 2 = P2, 3 = P3, 4 = Short P, 5 = Q1
        # 6 = Q2, 7 = Q3, 8 = Short Q, 9 = OSQ, 10 = R, 11 = R2
        # 12 = Time Trial
        ("m_time_offset", ctypes.c_uint8),  # Time in minutes the forecast is for
        ("m_weather", ctypes.c_uint8),
        # Weather - 0 = clear, 1 = light cloud, 2 = overcast
        # 3 = light rain, 4 = heavy rain, 5 = storm
        ("m_track_temperature", ctypes.c_int8),  # Track temp. in degrees Celsius
        ("m_track_temperature_change", ctypes.c_int8),
        # Track temp. change – 0 = up, 1 = down, 2 = no change
        ("m_air_temperature", ctypes.c_int8),  # Air temp. in degrees celsius
        ("m_air_temperature_change", ctypes.c_int8),
        # Air temp. change – 0 = up, 1 = down, 2 = no change
        ("m_rain_percentage", ctypes.c_uint8),  # Rain percentage (0-100)
    ]


class PacketSessionData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),  # Header
        ("m_weather", ctypes.c_uint8),
        # Weather - 0 = clear, 1 = light cloud, 2 = overcast
        # 3 = light rain, 4 = heavy rain, 5 = storm
        ("m_track_temperature", ctypes.c_int8),  # Track temp. in degrees celsius
        ("m_air_temperature", ctypes.c_int8),  # Air temp. in degrees celsius
        ("m_total_laps", ctypes.c_uint8),  # Total number of laps in this race
        ("m_track_length", ctypes.c_uint16),  # Track length in metres
        ("m_session_type", ctypes.c_uint8),
        # 0 = unknown, 1 = P1, 2 = P2, 3 = P3, 4 = Short P
        # 5 = Q1, 6 = Q2, 7 = Q3, 8 = Short Q, 9 = OSQ
        # 10 = R, 11 = R2, 12 = R3, 13 = Time Trial
        ("m_track_id", ctypes.c_int8),  # -1 for unknown, 0-21 for tracks, see appendix
        ("m_formula", ctypes.c_uint8),
        # Formula, 0 = F1 Modern, 1 = F1 Classic, 2 = F2,
        # 3 = F1 Generic
        ("m_session_time_left", ctypes.c_uint16),  # Time left in session in seconds
        ("m_session_duration", ctypes.c_uint16),  # Session duration in seconds
        ("m_pit_speed_limit", ctypes.c_uint8),  # Pit speed limit in kilometres per hour
        ("m_game_paused", ctypes.c_uint8),  # Whether the game is paused
        ("m_is_spectating", ctypes.c_uint8),  # Whether the player is spectating
        ("m_spectator_car_index", ctypes.c_uint8),  # Index of the car being spectated
        ("m_sli_pro_native_support", ctypes.c_uint8),
        # SLI Pro support, 0 = inactive, 1 = active
        ("m_num_marshal_zones", ctypes.c_uint8),  # Number of marshal zones to follow
        ("m_marshal_zones", MarshalZone * 21),  # List of marshal zones – max 21
        ("m_safety_car_status", ctypes.c_uint8),  # 0 = no safety car, 1 = full
        # 2 = virtual, 3 = formation lap
        ("m_network_game", ctypes.c_uint8),  # 0 = offline, 1 = online
        ("m_num_weather_forecast_samples", ctypes.c_uint8),
        # Number of weather samples to follow
        ("m_weather_forecast_samples", WeatherForecastSample * 64),
        # Array of weather forecast samples
        ("m_forecast_accuracy", ctypes.c_uint8),  # 0 = Perfect, 1 = Approximate
        ("m_ai_difficulty", ctypes.c_uint8),  # AI Difficulty rating – 0-110
        ("m_season_link_identifier", ctypes.c_uint32),
        # Identifier for season - persists across saves
        ("m_weekend_link_identifier", ctypes.c_uint32),
        # Identifier for weekend - persists across saves
        ("m_session_link_identifier", ctypes.c_uint32),
        # Identifier for session - persists across saves
        ("m_pit_stop_window_ideal_lap", ctypes.c_uint8),
        # Ideal lap to pit on for current strategy (player)
        ("m_pit_stop_window_latest_lap", ctypes.c_uint8),
        # Latest lap to pit on for current strategy (player)
        ("m_pit_stop_rejoin_position", ctypes.c_uint8),
        # Predicted position to rejoin at (player)
        ("m_steering_assist", ctypes.c_uint8),  # 0 = off, 1 = on
        ("m_braking_assist", ctypes.c_uint8),  # 0 = off, 1 = low, 2 = medium, 3 = high
        ("m_gearbox_assist", ctypes.c_uint8),
        # 1 = manual, 2 = manual & suggested gear, 3 = auto
        ("m_pit_assist", ctypes.c_uint8),  # 0 = off, 1 = on
        ("m_pit_release_assist", ctypes.c_uint8),  # 0 = off, 1 = on
        ("m_ersassist", ctypes.c_uint8),  # 0 = off, 1 = on
        ("m_drsassist", ctypes.c_uint8),  # 0 = off, 1 = on
        ("m_dynamic_racing_line", ctypes.c_uint8),
        # 0 = off, 1 = corners only, 2 = full
        ("m_dynamic_racing_line_type", ctypes.c_uint8),  # 0 = 2D, 1 = 3D
        ("m_game_mode", ctypes.c_uint8),
        ("m_rule_set", ctypes.c_uint8),
        ("m_time_of_day", ctypes.c_uint32),
        ("m_session_length", ctypes.c_uint8),

        ("m_speed_units_lead_player", ctypes.c_uint8),
        ("m_temperature_units_lead_player", ctypes.c_uint8),
        ("m_speed_units_secondary_player", ctypes.c_uint8),
        ("m_temperature_units_secondary_player", ctypes.c_uint8),
        ("m_num_safety_car_periods", ctypes.c_uint8),
        ("m_num_virtual_safety_car_periods", ctypes.c_uint8),
        ("m_num_red_flag_periods", ctypes.c_uint8),
        ("m_equalCarPerformance", ctypes.c_uint8),
        ("m_recoveryMode", ctypes.c_uint8),
        ("m_flashbackLimit", ctypes.c_uint8),
        ("m_surfaceType", ctypes.c_uint8),
        ("m_lowFuelMode", ctypes.c_uint8),
        ("m_raceStarts", ctypes.c_uint8),
        ("m_tyreTemperature", ctypes.c_uint8),
        ("m_pitLaneTyreSim", ctypes.c_uint8),
        ("m_carDamage", ctypes.c_uint8),
        ("m_carDamageRate", ctypes.c_uint8),
        ("m_collisions", ctypes.c_uint8),
        ("m_collisionsOffForFirstLapOnly", ctypes.c_uint8),
        ("m_mpUnsafePitRelease", ctypes.c_uint8),
        ("m_mpOffForGriefing", ctypes.c_uint8),
        ("m_cornerCuttingStringency", ctypes.c_uint8),
        ("m_parcFermeRules", ctypes.c_uint8),
        ("m_pitStopExperience", ctypes.c_uint8),
        ("m_safetyCar", ctypes.c_uint8),
        ("m_safetyCarExperience", ctypes.c_uint8),
        ("m_formationLap", ctypes.c_uint8),
        ("m_formationLapExperience", ctypes.c_uint8),
        ("m_redFlags", ctypes.c_uint8),
        ("m_affectsLicenceLevelSolo", ctypes.c_uint8),
        ("m_affectsLicenceLevelMP", ctypes.c_uint8),
        ("m_numSessionsInWeekend", ctypes.c_uint8),
        ("m_weekendStructure", ctypes.c_uint8*12),
        ("m_sector2LapDistanceStart", ctypes.c_float),
        ("m_sector3LapDistanceStart", ctypes.c_float)
        

    ]


class LapData(Packet):
    _fields_ = [
        ("m_last_lap_time_in_ms", ctypes.c_uint32),  # Last lap time in milliseconds
        ("m_current_lap_time_in_ms", ctypes.c_uint32),
        # Current time around the lap in milliseconds
        ("m_sector1_time_in_ms", ctypes.c_uint16),  # Sector 1 time in milliseconds
        ("m_sector1_time_in_minutes", ctypes.c_uint8),
        ("m_sector2_time_in_ms", ctypes.c_uint16),  # Sector 2 time in milliseconds
        ("m_sector2_time_in_minutes", ctypes.c_uint8),

        ("m_deltaToCarInFrontMSPart", ctypes.c_uint16),
        ("m_deltaToCarInFrontMinutesPart", ctypes.c_uint8),

        ("m_deltaToRaceLeaderMSPart", ctypes.c_uint16),
        ("m_deltaToRaceLeaderMinutesPart", ctypes.c_uint8),

        ("m_lap_distance", ctypes.c_float),
        # Distance vehicle is around current lap in metres – could
        # be negative if line hasn’t been crossed yet
        ("m_total_distance", ctypes.c_float),
        # Total distance travelled in session in metres – could
        # be negative if line hasn’t been crossed yet
        ("m_safety_car_delta", ctypes.c_float),  # Delta in seconds for safety car
        ("m_car_position", ctypes.c_uint8),  # Car race position
        ("m_current_lap_num", ctypes.c_uint8),  # Current lap number
        ("m_pit_status", ctypes.c_uint8),  # 0 = none, 1 = pitting, 2 = in pit area
        ("m_num_pit_stops", ctypes.c_uint8),  # Number of pit stops taken in this race
        ("m_sector", ctypes.c_uint8),  # 0 = sector1, 1 = sector2, 2 = sector3
        ("m_current_lap_invalid", ctypes.c_uint8),
        # Current lap invalid - 0 = valid, 1 = invalid
        ("m_penalties", ctypes.c_uint8),
        # Accumulated time penalties in seconds to be added
        ("m_total_warnings", ctypes.c_uint8),  # Accumulated number of warnings issued
        ("m_corner_cutting_warnings", ctypes.c_uint8),
        ("m_num_unserved_drive_through_pens", ctypes.c_uint8),
        # Num drive through pens left to serve
        ("m_num_unserved_stop_go_pens", ctypes.c_uint8),
        # Num stop go pens left to serve
        ("m_grid_position", ctypes.c_uint8),
        # Grid position the vehicle started the race in
        ("m_driver_status", ctypes.c_uint8),
        # Status of driver - 0 = in garage, 1 = flying lap
        # 2 = in lap, 3 = out lap, 4 = on track
        ("m_result_status", ctypes.c_uint8),
        # Result status - 0 = invalid, 1 = inactive, 2 = active
        # 3 = finished, 4 = didnotfinish, 5 = disqualified
        # 6 = not classified, 7 = retired
        ("m_pit_lane_timer_active", ctypes.c_uint8),
        # Pit lane timing, 0 = inactive, 1 = active
        ("m_pit_lane_time_in_lane_in_ms", ctypes.c_uint16),
        # If active, the current time spent in the pit lane in ms
        ("m_pit_stop_timer_in_ms", ctypes.c_uint16),
        # Time of the actual pit stop in ms
        ("m_pit_stop_should_serve_pen", ctypes.c_uint8),
        # Whether the car should serve a penalty at this stop
        ("m_speedTrapFastestSpeed", ctypes.c_float),
        ("m_speedTrapFastestLap", ctypes.c_uint8),
    ]


class PacketLapData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),  # Header
        ("m_lap_data", LapData * 22),  # Lap data for all cars on track
        ("m_time_trial_pb_car_idx", ctypes.c_uint8),
        ("m_time_trial_rival_car_idx", ctypes.c_int8),
    ]


class FastestLap(Packet):
    _fields_ = [
        ("m_vehicle_idx", ctypes.c_uint8),  # Vehicle index of car achieving fastest lap
        ("m_lap_time", ctypes.c_float),  # Lap time is in seconds
    ]


class Retirement(Packet):
    _fields_ = [
        ("m_vehicle_idx", ctypes.c_uint8),  # Vehicle index of car retiring
        ("m_reason", ctypes.c_uint8),
    ]

class DRSDisabled(Packet):
    _fields_ = [
        ("m_reason", ctypes.c_uint8),
    ]


class TeamMateInPits(Packet):
    _fields_ = [
        ("m_vehicle_idx", ctypes.c_uint8),  # Vehicle index of team mate
    ]


class RaceWinner(Packet):
    _fields_ = [
        ("m_vehicle_idx", ctypes.c_uint8),  # Vehicle index of the race winner
    ]


class Penalty(Packet):
    _fields_ = [
        ("m_penalty_type", ctypes.c_uint8),  # Penalty type – see Appendices
        ("m_infringement_type", ctypes.c_uint8),  # Infringement type – see Appendices
        ("m_vehicle_idx", ctypes.c_uint8),
        # Vehicle index of the car the penalty is applied to
        ("m_other_vehicle_idx", ctypes.c_uint8),
        # Vehicle index of the other car involved
        ("m_time", ctypes.c_uint8),
        # Time gained, or time spent doing action in seconds
        ("m_lap_num", ctypes.c_uint8),  # Lap the penalty occurred on
        ("m_places_gained", ctypes.c_uint8),  # Number of places gained by this
    ]


class SpeedTrap(Packet):
    _fields_ = [
        ("m_vehicle_idx", ctypes.c_uint8),
        # Vehicle index of the vehicle triggering speed trap
        ("m_speed", ctypes.c_float),  # Top speed achieved in kilometres per hour
        ("m_overall_fastest_in_session", ctypes.c_uint8),
        # Overall fastest speed in session = 1, otherwise 0
        ("m_driver_fastest_in_session", ctypes.c_uint8),
        # Fastest speed for driver in session = 1, otherwise 0
        ("m_fastest_vehicukle_idx_in_session", ctypes.c_uint8),
        ("m_fastestSpeedInSession", ctypes.c_float), 
    ]


class StartLights(Packet):
    _fields_ = [
        ("m_num_lights", ctypes.c_uint8),  # Number of lights showing
    ]


class DriveThroughPenaltyServed(Packet):
    _fields_ = [
        ("m_vehicle_idx", ctypes.c_uint8),
        # Vehicle index of the vehicle serving drive through
    ]


class StopGoPenaltyServed(Packet):
    _fields_ = [
        ("m_vehicle_idx", ctypes.c_uint8),  # Vehicle index of the vehicle serving stop go
        ("m_stop_time", ctypes.c_float),  # Time spent serving stop go in seconds
    ]


class Flashback(Packet):
    _fields_ = [
        ("m_flashback_frame_identifier", ctypes.c_uint32),
        # Frame identifier flashed back to
        ("m_flashback_session_time", ctypes.c_float),  # Session time flashed back to
    ]


class Buttons(Packet):
    _fields_ = [
        ("m_", ctypes.c_uint32),
        # Bit flags specifying which buttons are being pressed
        # currently - see appendices
    ]


class Overtake(Packet):
    _fields_ = [
        ("m_overtakingVehicleIdx", ctypes.c_uint8),
        ("m_beingOvertakenVehicleIdx", ctypes.c_uint8),
    ]

class SafetyCar(Packet):
    _fields_ = [
        ("m_safetyCarType", ctypes.c_uint8),
        ("m_eventType", ctypes.c_uint8),
    ]


class Collision(Packet):
    _fields_ = [
        ("m_vehicle1Idx", ctypes.c_uint8),
        ("m_vehicle2Idx", ctypes.c_uint8),
    ]


class EventDataDetails(ctypes.Union, PacketMixin):  # Potentiel Problème ici
    _fields_ = [
        ("m_fastest_lap", FastestLap),
        ("m_retirement", Retirement),
        ("m_drs_disabled", DRSDisabled),
        ("m_team_mate_in_pits", TeamMateInPits),
        ("m_race_winner", RaceWinner),
        ("m_penalty", Penalty),
        ("m_speed_trap", SpeedTrap),
        ("m_start_lights", StartLights),
        ("m_drive_through_penalty_served", DriveThroughPenaltyServed),
        ("m_stop_go_penalty_served", StopGoPenaltyServed),
        ("m_flashback", Flashback),
        ("m_buttons", Buttons),
        ("m_overtake", Overtake),
        ("m_satefy_car", SafetyCar),
        ("m_collision", Collision)
    ]


class PacketEventData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),  # Header
        ("m_event_string_code", ctypes.c_uint8 * 4),  # Event string code, see below
        ("m_event_details", EventDataDetails),
        # Event details - should be interpreted differently
        # for each type
    ]

class LiveryColour(Packet):
    _fields_ = [
        ("m_red", ctypes.c_uint8),
        ("m_green", ctypes.c_uint8),
        ("m_blue", ctypes.c_uint8),
    ]


class ParticipantData(Packet):
    _fields_ = [
        ("m_ai_controlled", ctypes.c_uint8),
        # Whether the vehicle is AI (1) or Human (0) controlled
        ("m_driver_id", ctypes.c_uint8),
        # Driver id - see appendix, 255 if network human
        ("m_network_id", ctypes.c_uint8),
        # Network id – unique identifier for network players
        ("m_team_id", ctypes.c_uint8),  # Team id - see appendix
        ("m_my_team", ctypes.c_uint8),  # My team flag – 1 = My Team, 0 = otherwise
        ("m_race_number", ctypes.c_uint8),  # Race number of the car
        ("m_nationality", ctypes.c_uint8),  # Nationality of the driver
        ("m_name", ctypes.c_char * 32),
        # Name of participant in UTF-8 format – null terminated
        # Will be truncated with … (U+2026) if too long
        ("m_your_telemetry", ctypes.c_uint8),
        # The player's UDP setting, 0 = restricted, 1 = public
        ("m_show_online_names", ctypes.c_uint8),
        ("m_tech_level", ctypes.c_uint16),
        ("m_platform", ctypes.c_uint8),
        ("m_num_colours", ctypes.c_uint8),
        ("m_livery_colour", LiveryColour * 4), # Colours for the car
    ]


class PacketParticipantsData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),  # Header
        ("m_num_active_cars", ctypes.c_uint8),
        # Number of active cars in the data – should match number of
        # cars on HUD
        ("m_participants", ParticipantData * 22),
    ]


class CarSetupData(Packet):
    _fields_ = [
        ("m_front_wing", ctypes.c_uint8),  # Front wing aero
        ("m_rear_wing", ctypes.c_uint8),  # Rear wing aero
        ("m_on_throttle", ctypes.c_uint8),
        # Differential adjustment on throttle (percentage)
        ("m_off_throttle", ctypes.c_uint8),
        # Differential adjustment off throttle (percentage)
        ("m_front_camber", ctypes.c_float),  # Front camber angle (suspension geometry)
        ("m_rear_camber", ctypes.c_float),  # Rear camber angle (suspension geometry)
        ("m_front_toe", ctypes.c_float),  # Front toe angle (suspension geometry)
        ("m_rear_toe", ctypes.c_float),  # Rear toe angle (suspension geometry)
        ("m_front_suspension", ctypes.c_uint8),  # Front suspension
        ("m_rear_suspension", ctypes.c_uint8),  # Rear suspension
        ("m_front_anti_roll_bar", ctypes.c_uint8),  # Front anti-roll bar
        ("m_rear_anti_roll_bar", ctypes.c_uint8),  # Front anti-roll bar
        ("m_front_suspension_height", ctypes.c_uint8),  # Front ride height
        ("m_rear_suspension_height", ctypes.c_uint8),  # Rear ride height
        ("m_brake_pressure", ctypes.c_uint8),  # Brake pressure (percentage)
        ("m_brake_bias", ctypes.c_uint8),  # Brake bias (percentage)
        ("m_engine_braking", ctypes.c_uint8),
        ("m_rear_left_tyre_pressure", ctypes.c_float),  # Rear left tyre pressure (PSI)
        ("m_rear_right_tyre_pressure", ctypes.c_float),
        # Rear right tyre pressure (PSI)
        ("m_front_left_tyre_pressure", ctypes.c_float),
        # Front left tyre pressure (PSI)
        ("m_front_right_tyre_pressure", ctypes.c_float),
        # Front right tyre pressure (PSI)
        ("m_ballast", ctypes.c_uint8),  # Ballast
        ("m_fuel_load", ctypes.c_float),  # Fuel load
    ]

    def __str__(self):
        string = ""
        for i in range(20):
            string += str(self.get_value(self._fields_[i][0])) + " "
        return string

    def __repr__(self):
        string = ""
        for i in range(20):
            string += str(self.get_value(self._fields_[i][0])) + " "
        return string


class PacketCarSetupData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),  # Header
        ("m_car_setups", CarSetupData * 22),
        ("m_nextFrontWingValue", ctypes.c_float)
    ]


class CarTelemetryData(Packet):
    _fields_ = [
        ("m_speed", ctypes.c_uint16),  # Speed of car in kilometres per hour
        ("m_throttle", ctypes.c_float),  # Amount of throttle applied (0.0 to 1.0)
        ("m_steer", ctypes.c_float),
        # Steering (-1.0 (full lock left) to 1.0 (full lock right))
        ("m_brake", ctypes.c_float),  # Amount of brake applied (0.0 to 1.0)
        ("m_clutch", ctypes.c_uint8),  # Amount of clutch applied (0 to 100)
        ("m_gear", ctypes.c_int8),  # Gear selected (1-8, N=0, R=-1)
        ("m_engine_rpm", ctypes.c_uint16),  # Engine RPM
        ("m_drs", ctypes.c_uint8),  # 0 = off, 1 = on
        ("m_rev_lights_percent", ctypes.c_uint8),  # Rev lights indicator (percentage)
        ("m_rev_lights_bit_value", ctypes.c_uint16),
        # Rev lights (bit 0 = leftmost LED, bit 14 = rightmost LED)
        ("m_brakes_temperature", ctypes.c_uint16 * 4),  # Brakes temperature (celsius)
        ("m_tyres_surface_temperature", ctypes.c_uint8 * 4),
        # Tyres surface temperature (celsius)
        ("m_tyres_inner_temperature", ctypes.c_uint8 * 4),
        # Tyres inner temperature (celsius)
        ("m_engine_temperature", ctypes.c_uint16),  # Engine temperature (celsius)
        ("m_tyres_pressure", ctypes.c_float * 4),  # Tyres pressure (PSI)
        ("m_surface_type", ctypes.c_uint8 * 4),  # Driving surface, see appendices
    ]


class PacketCarTelemetryData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),  # Header
        ("m_car_telemetry_data", CarTelemetryData * 22),
        ("m_mfd_panel_index", ctypes.c_uint8),
        # Index of MFD panel open - 255 = MFD closed
        # Single player, race – 0 = Car setup, 1 = Pits
        # 2 = Damage, 3 =  Engine, 4 = Temperatures
        # May vary depending on game mode
        ("m_mfd_panel_index_secondary_player", ctypes.c_uint8),  # See above
        ("m_suggested_gear", ctypes.c_int8),  # Suggested gear for the player (1-8)
        # 0 if no gear suggested
    ]


class CarStatusData(Packet):
    _fields_ = [
        ("m_traction_control", ctypes.c_uint8),
        # Traction control - 0 = off, 1 = medium, 2 = full
        ("m_anti_lock_brakes", ctypes.c_uint8),  # 0 (off) - 1 (on)
        ("m_fuel_mix", ctypes.c_uint8),
        # Fuel mix - 0 = lean, 1 = standard, 2 = rich, 3 = max
        ("m_front_brake_bias", ctypes.c_uint8),  # Front brake bias (percentage)
        ("m_pit_limiter_status", ctypes.c_uint8),
        # Pit limiter status - 0 = off, 1 = on
        ("m_fuel_in_tank", ctypes.c_float),  # Current fuel mass
        ("m_fuel_capacity", ctypes.c_float),  # Fuel capacity
        ("m_fuel_remaining_laps", ctypes.c_float),
        # Fuel remaining in terms of laps (value on MFD)
        ("m_max_rpm", ctypes.c_uint16),  # Cars max RPM, point of rev limiter
        ("m_idle_rpm", ctypes.c_uint16),  # Cars idle RPM
        ("m_max_gears", ctypes.c_uint8),  # Maximum number of gears
        ("m_drs_allowed", ctypes.c_uint8),  # 0 = not allowed, 1 = allowed
        ("m_drs_activation_distance", ctypes.c_uint16),
        # 0 = DRS not available, non-zero - DRS will be available
        # in [X] metres
        ("m_actual_tyre_compound", ctypes.c_uint8),
        # F1 Modern - 16 = C5, 17 = C4, 18 = C3, 19 = C2, 20 = C1
        # 7 = inter, 8 = wet
        # F1 Classic - 9 = dry, 10 = wet
        # F2 – 11 = super soft, 12 = soft, 13 = medium, 14 = hard
        # 15 = wet
        ("m_visual_tyre_compound", ctypes.c_uint8),
        # F1 visual (can be different from actual compound)
        # 16 = soft, 17 = medium, 18 = hard, 7 = inter, 8 = wet
        # F1 Classic – same as above
        # F2 ‘19, 15 = wet, 19 – super soft, 20 = soft
        # 21 = medium , 22 = hard
        ("m_tyres_age_laps", ctypes.c_uint8),  # Age in laps of the current set of tyres
        ("m_vehicle_fia_flags", ctypes.c_int8),
        # -1 = invalid/unknown, 0 = none, 1 = green
        # 2 = blue, 3 = yellow, 4 = red
        ("m_engine_power_ice", ctypes.c_float),
        ("m_engine_power_mguk", ctypes.c_float),
        ("m_ers_store_energy", ctypes.c_float),  # ERS energy store in Joules
        ("m_ers_deploy_mode", ctypes.c_uint8),
        # ERS deployment mode, 0 = none, 1 = medium
        # 2 = hotlap, 3 = overtake
        ("m_ers_harvested_this_lap_mguk", ctypes.c_float),
        # ERS energy harvested this lap by MGU-K
        ("m_ers_harvested_this_lap_mguh", ctypes.c_float),
        # ERS energy harvested this lap by MGU-H
        ("m_ers_deployed_this_lap", ctypes.c_float),  # ERS energy deployed this lap
        ("m_network_paused", ctypes.c_uint8),
        # Whether the car is paused in a network game
    ]


class PacketCarStatusData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),  # Header
        ("m_car_status_data", CarStatusData * 22),
    ]


class FinalClassificationData(Packet):
    _fields_ = [
        ("m_position", ctypes.c_uint8),  # Finishing position
        ("m_num_laps", ctypes.c_uint8),  # Number of laps completed
        ("m_grid_position", ctypes.c_uint8),  # Grid position of the car
        ("m_points", ctypes.c_uint8),  # Number of points scored
        ("m_num_pit_stops", ctypes.c_uint8),  # Number of pit stops made
        ("m_result_status", ctypes.c_uint8),
        # Result status - 0 = invalid, 1 = inactive, 2 = active
        # 3 = finished, 4 = didnotfinish, 5 = disqualified
        # 6 = not classified, 7 = retired
        # Best lap time of the session in milliseconds
        ("m_result_reason", ctypes.c_uint8), # Result reason
        ("m_best_lap_time_in_ms", ctypes.c_uint32),
        # Total race time in seconds without penalties
        ("m_total_race_time", ctypes.c_double),
        ("m_penalties_time", ctypes.c_uint8),  # Total penalties accumulated in seconds
        # Number of penalties applied to this driver
        ("m_num_penalties", ctypes.c_uint8),
        ("m_num_tyre_stints", ctypes.c_uint8),  # Number of tyres stints up to maximum
        # Actual tyres used by this driver
        ("m_tyre_stints_actual", ctypes.c_uint8 * 8),
        # Visual tyres used by this driver
        ("m_tyre_stints_visual", ctypes.c_uint8 * 8),
        ("m_tyreStintsEndLaps", ctypes.c_uint8 * 8),
    ]


class PacketFinalClassificationData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),  # Header
        ("m_num_cars", ctypes.c_uint8),  # Number of cars in the final classification
        ("m_classification_data", FinalClassificationData * 22),
    ]


class LobbyInfoData(Packet):
    _fields_ = [
        ("m_ai_controlled", ctypes.c_uint8),
        # Whether the vehicle is AI (1) or Human (0) controlled
        ("m_team_id", ctypes.c_uint8),
        # Team id - see appendix (255 if no team currently selected)
        ("m_nationality", ctypes.c_uint8),  # Nationality of the driver
        ("m_platform", ctypes.c_uint8),
        # Name of participant in UTF-8 format – null terminated
        ("m_name", ctypes.c_char * 32),
        # Will be truncated with ... (U+2026) if too long
        ("m_car_number", ctypes.c_uint8),  # Car number of the player
        ("m_your_telemetry", ctypes.c_uint8),
        ("m_show_online_names", ctypes.c_uint8),
        ("m_tech_level", ctypes.c_uint16),
        ("m_ready_status", ctypes.c_uint8),  # 0 = not ready, 1 = ready, 2 = spectating
    ]


class PacketLobbyInfoData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),  # Header
        # Packet specific data
        ("m_num_players", ctypes.c_uint8),  # Number of players in the lobby data
        ("m_lobby_players", LobbyInfoData * 22),
    ]


class CarDamageData(Packet):
    _fields_ = [
        ("m_tyres_wear", ctypes.c_float * 4),  # Tyre wear (percentage)
        ("m_tyres_damage", ctypes.c_uint8 * 4),  # Tyre damage (percentage)
        ("m_brakes_damage", ctypes.c_uint8 * 4),  # Brakes damage (percentage)
        ("m_tyre_blisters", ctypes.c_uint8 * 4),  # Brakes damage (percentage)
        # Front left wing damage (percentage)
        ("m_front_left_wing_damage", ctypes.c_uint8),
        # Front right wing damage (percentage)
        ("m_front_right_wing_damage", ctypes.c_uint8),
        ("m_rear_wing_damage", ctypes.c_uint8),  # Rear wing damage (percentage)
        ("m_floor_damage", ctypes.c_uint8),  # Floor damage (percentage)
        ("m_diffuser_damage", ctypes.c_uint8),  # Diffuser damage (percentage)
        ("m_sidepod_damage", ctypes.c_uint8),  # Sidepod damage (percentage)
        ("m_drs_fault", ctypes.c_uint8),  # Indicator for DRS fault, 0 = OK, 1 = fault
        ("m_ers_fault", ctypes.c_uint8),
        ("m_gear_box_damage", ctypes.c_uint8),  # Gear box damage (percentage)
        ("m_engine_damage", ctypes.c_uint8),  # Engine damage (percentage)
        ("m_engine_mguhwear", ctypes.c_uint8),  # Engine wear MGU-H (percentage)
        ("m_engine_eswear", ctypes.c_uint8),  # Engine wear ES (percentage)
        ("m_engine_cewear", ctypes.c_uint8),  # Engine wear CE (percentage)
        ("m_engine_icewear", ctypes.c_uint8),  # Engine wear ICE (percentage)
        ("m_engine_mgukwear", ctypes.c_uint8),  # Engine wear MGU-K (percentage)
        ("m_engine_tcwear", ctypes.c_uint8),  # Engine wear TC (percentage)
        ("m_engine_blown", ctypes.c_uint8),
        ("m_engine_seized", ctypes.c_uint8),
    ]


class PacketCarDamageData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),  # Header
        ("m_car_damage_data", CarDamageData * 22),
    ]


class LapHistoryData(Packet):
    _fields_ = [
        ("m_lap_time_in_ms", ctypes.c_uint32),  # Lap time in milliseconds
        ("m_sector1_time_in_ms", ctypes.c_uint16),  # Sector 1 time in milliseconds
        ("m_sector1_time_in_minutes_part", ctypes.c_uint8),
        ("m_sector2_time_in_ms", ctypes.c_uint16),  # Sector 2 time in milliseconds
        ("m_sector2_time_in_minutes_part", ctypes.c_uint8),
        ("m_sector3_time_in_ms", ctypes.c_uint16),  # Sector 3 time in milliseconds
        ("m_sector3_time_in_minutes_part", ctypes.c_uint8),
        ("m_lap_valid_bit_flags", ctypes.c_uint8),
        # 0x01 bit set-lap valid,      0x02 bit set-sector 1 valid
        # 0x04 bit set-sector 2 valid, 0x08 bit set-sector 3 valid
    ]


class TyreStintHistoryData(Packet):
    _fields_ = [
        # Lap the tyre usage ends on (255 of current tyre)
        ("m_end_lap", ctypes.c_uint8),
        ("m_tyre_actual_compound", ctypes.c_uint8),  # Actual tyres used by this driver
        ("m_tyre_visual_compound", ctypes.c_uint8),  # Visual tyres used by this driver
    ]


class PacketSessionHistoryData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),  # Header
        ("m_car_idx", ctypes.c_uint8),  # Index of the car this lap data relates to
        # Num laps in the data (including current partial lap)
        ("m_num_laps", ctypes.c_uint8),
        ("m_num_tyre_stints", ctypes.c_uint8),  # Number of tyre stints in the data
        # Lap the best lap time was achieved on
        ("m_best_lap_time_lap_num", ctypes.c_uint8),
        # Lap the best Sector 1 time was achieved on
        ("m_best_sector1_lap_num", ctypes.c_uint8),
        # Lap the best Sector 2 time was achieved on
        ("m_best_sector2_lap_num", ctypes.c_uint8),
        # Lap the best Sector 3 time was achieved on
        ("m_best_sector3_lap_num", ctypes.c_uint8),
        ("m_lap_history_data", LapHistoryData * 100),  # 100 laps of data max
        ("m_tyre_stints_history_data", TyreStintHistoryData * 8),
    ]

class TyreSetData(Packet):
    _fields_ = [
        ("m_actual_tyre_compound", ctypes.c_uint8),
        ("m_visual_tyre_compound", ctypes.c_uint8),
        ("m_wear", ctypes.c_uint8),
        ("m_available", ctypes.c_uint8),
        ("m_recommanded_session", ctypes.c_uint8),
        ("m_life_span", ctypes.c_uint8),
        ("m_usable_life", ctypes.c_uint8),
        ("m_lap_delta_time", ctypes.c_uint16),
        ("m_fitted", ctypes.c_uint8)
    ]

class PacketTyreSetsData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),
        ("m_car_idx", ctypes.c_uint8),
        ("m_tyre_set_data", TyreSetData*20),
        ("m_fitted_idx", ctypes.c_uint8)
    ]

class PacketMotionExData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),  # Header
        # Extra player car ONLY data
        ("m_suspension_position", ctypes.c_float * 4),
        # Note: All wheel arrays have the following order:
        ("m_suspension_velocity", ctypes.c_float * 4),  # RL, RR, FL, FR
        ("m_suspension_acceleration", ctypes.c_float * 4),  # RL, RR, FL, FR
        ("m_wheel_speed", ctypes.c_float * 4),  # Speed of each wheel
        ("m_wheel_slip_ratio", ctypes.c_float * 4),  # Slip ratio for each wheel
        ("m_wheel_slip_angle", ctypes.c_float * 4),
        ("m_wheel_lat_force", ctypes.c_float * 4),
        ("m_wheel_long_force", ctypes.c_float * 4),
        ("m_height_of_cog_above_ground", ctypes.c_float),
        ("m_local_velocity_x", ctypes.c_float),  # Velocity in local space
        ("m_local_velocity_y", ctypes.c_float),  # Velocity in local space
        ("m_local_velocity_z", ctypes.c_float),  # Velocity in local space
        ("m_angular_velocity_x", ctypes.c_float),  # Angular velocity x-component
        ("m_angular_velocity_y", ctypes.c_float),  # Angular velocity y-component
        ("m_angular_velocity_z", ctypes.c_float),  # Angular velocity z-component
        ("m_angular_acceleration_x", ctypes.c_float),  # Angular velocity x-component
        ("m_angular_acceleration_y", ctypes.c_float),  # Angular velocity y-component
        ("m_angular_acceleration_z", ctypes.c_float),  # Angular velocity z-component
        ("m_front_wheels_angle", ctypes.c_float),
        ("m_wheelVertForce", ctypes.c_float*4),
        # Current front wheels angle in radians
        ("m_front_aero_height", ctypes.c_float),
        ("m_rear_aero_height", ctypes.c_float),  
        ("m_front_roll_angle", ctypes.c_float),
        ("m_rear_roll_angle", ctypes.c_float),
        ("m_chassis_yaw", ctypes.c_float),
        ("m_chassis_pitch", ctypes.c_float),
        ("m_wheel_camber", ctypes.c_float * 4),
        ("m_wheel_camber_gain", ctypes.c_float * 4),
    ]


class TimeTrialDataSet(Packet):
    _fields_ = [
        ("m_car_idx", ctypes.c_uint8),
        ("m_team_id", ctypes.c_uint8),
        ("m_lap_time_in_ms", ctypes.c_uint32),
        ("m_sector1_time_in_ms", ctypes.c_uint32),
        ("m_sector2_time_in_ms", ctypes.c_uint32),
        ("m_sector3_time_in_ms", ctypes.c_uint32),
        ("m_traction_control", ctypes.c_uint8),
        ("m_gearbox_assis", ctypes.c_uint8),
        ("m_anti_lock_brakes", ctypes.c_uint8),
        ("m_equal_car_performance", ctypes.c_uint8),
        ("m_custom_setup", ctypes.c_uint8),
        ("m_valid", ctypes.c_uint8),
    ]

class PacketTimeTrialData(Packet):
    _fields_ = [
        ("m_header", PacketHeader),
        ("m_playerSessionBestDataSet", TimeTrialDataSet),
        ("m_personalBestDataSet", TimeTrialDataSet),
        ("m_rivalDataSet", TimeTrialDataSet)
    ]

class PacketLapPositions(Packet):
    _fields_ = [
        ("m_header", PacketHeader),  # Header
        ("m_num_laps", ctypes.c_uint8),  # Number of laps in the data
        ("m_lap_start", ctypes.c_uint8),  # Index of the lap where the data starts, 0 indexed
        ("m_position_for_vehicle_idx", ctypes.c_uint8 * 50 * 22)
    ]

HEADER_FIELD_TO_PACKET_TYPE = {
    0: PacketMotionData,
    1: PacketSessionData,
    2: PacketLapData,
    3: PacketEventData,
    4: PacketParticipantsData,
    5: PacketCarSetupData,
    6: PacketCarTelemetryData,
    7: PacketCarStatusData,
    8: PacketFinalClassificationData,
    9: PacketLobbyInfoData,
    10: PacketCarDamageData,
    11: PacketSessionHistoryData,
    12:PacketTyreSetsData,
    13:PacketMotionExData,
    14:PacketTimeTrialData,
    15:PacketLapPositions
}
import time
from Bot.Session import SESSION
from utils.dictionnaries import session_dictionary, weather_dictionary, color_flag_dict

safetyCarStatusDict = {
    0: "Nenhum",
    1: "Safety Car Completo",
    2: "Safety Car Virtual",
    3: "Volta de Formação",
}

corrida_finalizada = False  # controle para não repetir
_grid_travado = False        # grid so trava quando o conjunto estiver consistente
_ultimo_session_type = None  # detecta a virada classificacao -> corrida


def start_udp_listener():
    global corrida_finalizada, _grid_travado, _ultimo_session_type
    from Bot.jogadores import get_jogadores,JOGADORES
    from dados.map_performance import atualizar_dados_motion, limpar_tudo

    listener = Listener()
    last_session_uid = None
    while True:
        pacote = listener.get()
        if not pacote:
            continue

        header, body = pacote
         # ── Reset ao detectar nova sessão ─────────────────────────
        if header.m_session_uid != last_session_uid:
            last_session_uid = header.m_session_uid
            limpar_tudo()
            for p in JOGADORES:
                p.grid_position   = 0
                p.posicao_final   = 0
                p.bestLapTime     = 0.0
            corrida_finalizada = False
            _grid_travado = False
            _ultimo_session_type = None
        # ──────────────────────────────────────────────────────────
        if header.m_packet_id == 1:  # PacketSessionData
            SESSION.atualizar(body)
            atualizar_SessionData(body)
            _st = int(getattr(body, "m_session_type", 0) or 0)
            if _st != _ultimo_session_type:
                if _st in (10, 11, 12, 15, 16, 17) and _ultimo_session_type not in (10, 11, 12, 15, 16, 17):
                    # Acabou de virar corrida: grid da classificacao nao vale.
                    for p in JOGADORES:
                        p.grid_position = 0
                    _grid_travado = False
                _ultimo_session_type = _st
        if header.m_packet_id == 4:  # PacketParticipantsData
            atualizar_participantes(body)

        if header.m_packet_id == 2:  # PacketLapData
            atualizar_lapdata(body)
            atualizar_penalidades(body)
        elif header.m_packet_id == 5:  # PacketCarSetupData
            atualizar_CarSetupData(body)
        elif header.m_packet_id == 12:
            atualizar_vida_util(body)
        elif header.m_packet_id == 6:
            atualizar_speed_trap(body)
        elif header.m_packet_id == 7:  # PacketCarStatusData
            atualizar_car_status(body)
        elif header.m_packet_id == 10:
            atualizar_damage_data(body)
        elif header.m_packet_id == 8:  # PacketFinalClassificationData
            atualizar_final_classification(body)
        elif header.m_packet_id == 11:
            atualizar_setores(body)
        elif header.m_packet_id == 0:
            for idx, car in enumerate(body.m_car_motion_data):
                tempo_volta = 0
                atualizar_dados_motion(idx, car, tempo_volta)
                # Coordenada para o mapa da melhor volta
                try:
                    from Bot.jogadores import JOGADORES as _JOG
                    if idx < len(_JOG):
                        _JOG[idx].pos_x = float(car.m_world_position_x)
                        _JOG[idx].pos_z = float(car.m_world_position_z)
                except Exception:
                    pass
        elif header.m_packet_id == 3:
            event_code = bytes(body.m_event_string_code).decode('utf-8', errors='ignore').strip("\x00")
            if event_code == "COLL":
                atualizar_colisao(body)
            elif event_code == "OTAK":
                atualizar_ultrapassagem(body)
            elif event_code == "SGSV":
                atualizar_pit_stop_served(body)
            


def atualizar_SessionData(pacote_session):
    session_type = getattr(pacote_session, "m_session_type", 0)
    SESSION.Seance = session_dictionary.get(session_type, "Desconhecida")
    SESSION.m_session_type = session_type

    SESSION.atualizar(pacote_session)
    SESSION.m_time_of_day = getattr(pacote_session, 'm_time_of_day', 0)
    currentLap = getattr(pacote_session, "m_current_lap_num", 0)
    clima = getattr(pacote_session, "m_weather", 0)
    air_temperature = getattr(pacote_session, "m_air_temperature", 0.0)
    track_temperature = getattr(pacote_session, "m_track_temperature", 0.0)
    total_laps = getattr(pacote_session, "m_total_laps", 0)
    track_id = getattr(pacote_session, "m_track_id", 0)

    nome_pista = SESSION.get_track_name(track_id)
    SESSION.track_name = nome_pista

    if pacote_session.m_num_weather_forecast_samples > 0:
        forecast = pacote_session.m_weather_forecast_samples[0]
        rain_percent = forecast.m_rain_percentage
    else:
        rain_percent = 0
    SESSION.rainPercentage = rain_percent

    # ── Bandeira: varre TODAS as zonas e pega a mais severa ──────
    # Prioridade: 4=vermelha > 3=amarela > 2=azul > 1=verde > 0=nada > -1=inválida
    n_zonas = int(getattr(pacote_session, "m_num_marshal_zones", 0) or 0)
    if n_zonas > 0:
        n_zonas = min(n_zonas, 21)  # o pacote tem no máx 21 zonas
        flags = []
        for i in range(n_zonas):
            try:
                flags.append(int(pacote_session.m_marshal_zones[i].m_zone_flag))
            except (IndexError, AttributeError, TypeError):
                pass

        if 4 in flags:
            flag_nome = "Vermelha"
        elif 3 in flags:
            flag_nome = "Amarela"
        elif 2 in flags:
            flag_nome = "Azul"
        elif 1 in flags:
            flag_nome = "Verde"
        else:
            flag_nome = "Verde"
    else:
        flag_nome = "Verde"

    SESSION.flag = flag_nome

    # ── Safety Car ──────────────────────────────────────────────
    safety_status = getattr(pacote_session, "m_safety_car_status", 0)
    SESSION.SafetyCarStatus = safetyCarStatusDict.get(safety_status, "Nenhum")

    # ── Session type / weather (redundância intencional — mantido) ──
    session_type = getattr(pacote_session, "m_session_type", 0)
    SESSION.Seance = session_dictionary.get(session_type, "Desconhecida")

    SESSION.weather = weather_dictionary.get(clima, "Limpo")

    SESSION.currentLap = currentLap
    SESSION.m_air_temperature = air_temperature
    SESSION.m_track_temperature = track_temperature
    SESSION.m_total_laps = total_laps

    # ── Pit stop window (do PacketSessionData) ──────────────────
    SESSION.m_pit_stop_window_ideal_lap  = int(getattr(pacote_session, 'm_pit_stop_window_ideal_lap', 0) or 0)
    SESSION.m_pit_stop_window_latest_lap = int(getattr(pacote_session, 'm_pit_stop_window_latest_lap', 0) or 0)
    SESSION.m_pit_stop_rejoin_position   = int(getattr(pacote_session, 'm_pit_stop_rejoin_position', 0) or 0)

    print("foi atualizado o session data")


def atualizar_speed_trap(pacote_telemetry):
    from Bot.jogadores import JOGADORES
    for idx, telemetry in enumerate(pacote_telemetry.m_car_telemetry_data):
        if idx < len(JOGADORES):
            piloto = JOGADORES[idx]
            piloto.speed_trap = float(telemetry.m_speed)
            piloto.throttle   = float(telemetry.m_throttle)
            piloto.brake      = float(telemetry.m_brake)
            piloto.gear       = int(telemetry.m_gear)
            piloto.rpm        = int(telemetry.m_engine_rpm)

            # Amostra a cada 10 metros da volta atual
            _dist = getattr(piloto, 'lap_distance', 0) or 0
            if _dist > 0:
                _amostras = getattr(piloto, '_amostras_atual', None)
                if _amostras is None:
                    _amostras = piloto._amostras_atual = []
                if not _amostras or _dist - _amostras[-1][0] >= 10:
                    _amostras.append((
                        round(_dist, 1),
                        float(telemetry.m_speed),
                        round(float(telemetry.m_throttle), 3),
                        round(float(telemetry.m_brake), 3),
                        round(getattr(piloto, 'currentLapTime', 0) or 0, 3),
                        int(telemetry.m_engine_rpm),
                        int(telemetry.m_gear),
                        int(telemetry.m_drs),
                        round(min(100.0, max(0.0,
                            (getattr(piloto, 'ers_store_energy', 0) or 0) / 4_000_000 * 100)), 1),
                        round(getattr(piloto, 'pos_x', 0) or 0, 1),
                        round(getattr(piloto, 'pos_z', 0) or 0, 1),
                        round(float(getattr(telemetry, 'm_steer', 0) or 0), 3),
                    ))
            
            # 🆕 DRS ATIVO (aberto agora) — vem do CarTelemetryData
            piloto.drs = int(telemetry.m_drs)   # 0 = fechado, 1 = aberto
            if not hasattr(piloto, 'tyres_temp_inner'):
                piloto.tyres_temp_inner = [0] * 4
            if not hasattr(piloto, 'tyres_temp_surface'):
                piloto.tyres_temp_surface = [0] * 4

            piloto.tyres_temp_inner[0:4]   = [float(t) for t in telemetry.m_tyres_inner_temperature[0:4]]
            piloto.tyres_temp_surface[0:4] = [float(t) for t in telemetry.m_tyres_surface_temperature[0:4]]

            # 🆕 Temperatura dos freios (array de 4: RL, RR, FL, FR)
            piloto.brakes_temperature = [float(t) for t in telemetry.m_brakes_temperature[0:4]]

            # 🆕 Pressão dos pneus (PSI)
            piloto.tyres_pressure = [float(p) for p in telemetry.m_tyres_pressure[0:4]]

def atualizar_CarSetupData(pacote_setup):
    from Bot.jogadores import JOGADORES
    from Bot.Session import SESSION

    session_type = getattr(SESSION, "m_session_type", 0)
    em_corrida = session_type in (10, 11, 12, 15, 16, 17)
    player_idx = getattr(pacote_setup.m_header, "m_player_car_index", 255)

    for idx, setup in enumerate(pacote_setup.m_car_setups):
        if idx < len(JOGADORES):
            if em_corrida and idx != player_idx:
                continue
            piloto = JOGADORES[idx]
            piloto.front_wing = int(setup.m_front_wing)
            piloto.rear_wing = int(setup.m_rear_wing)
            piloto.diff_on_throttle = int(setup.m_on_throttle)
            piloto.diff_off_throttle = int(setup.m_off_throttle)
            piloto.brake_pressure = int(setup.m_brake_pressure)
            piloto.brake_bias = int(setup.m_brake_bias)
            piloto.front_suspension = int(setup.m_front_suspension)
            piloto.rear_suspension = int(setup.m_rear_suspension)
            piloto.front_anti_roll_bar = int(setup.m_front_anti_roll_bar)
            piloto.rear_anti_roll_bar = int(setup.m_rear_anti_roll_bar)
            piloto.front_suspension_height = int(setup.m_front_suspension_height)
            piloto.rear_suspension_height = int(setup.m_rear_suspension_height)
            piloto.tyre_pressure_fl = float(setup.m_front_left_tyre_pressure)
            piloto.tyre_pressure_fr = float(setup.m_front_right_tyre_pressure)
            piloto.tyre_pressure_rl = float(setup.m_rear_left_tyre_pressure)
            piloto.tyre_pressure_rr = float(setup.m_rear_right_tyre_pressure)
            piloto.fuel_load = float(setup.m_fuel_load)
            piloto.fuelRemainingLaps = float(setup.m_fuel_load)
            if not hasattr(piloto, 'setup_array'):
                piloto.setup_array = []
            piloto.setup_array = [setup.m_front_wing, setup.m_rear_wing]


def atualizar_vida_util(pacote_tyre_life):
    from Bot.jogadores import JOGADORES
    car_idx = pacote_tyre_life.m_car_idx
    if car_idx < len(JOGADORES):
        piloto = JOGADORES[car_idx]
        for tyre_life in pacote_tyre_life.m_tyre_set_data:
            piloto.tyre_life = tyre_life.m_usable_life
            piloto.tyre_set_data = tyre_life.m_life_span
            piloto.m_lap_delta_time = tyre_life.m_lap_delta_time


def atualizar_final_classification(pacote_final):
    from Bot.jogadores import JOGADORES

    num_cars = int(getattr(pacote_final, "m_num_cars", 0) or 0)
    if num_cars <= 0:
        num_cars = len(pacote_final.m_classification_data)

    for idx, data in enumerate(pacote_final.m_classification_data):
        if idx >= len(JOGADORES):
            break
        if idx >= num_cars:
            break  # entradas acima de m_num_cars são lixo

        piloto = JOGADORES[idx]

        # Melhor volta da sessão
        piloto.bestLapTime = data.m_best_lap_time_in_ms / 1000.0

        # Posição final — m_position é 1-indexado (0 = inválido)
        pos_final = int(data.m_position)
        if pos_final > 0:
            piloto.posicao_final = pos_final
            piloto.position = pos_final   # aqui é a posição REAL de chegada

        # Grid oficial da classificacao final: e a fonte definitiva.
        # Se a captura da largada travou algo errado, aqui corrige.
        grid_final = int(getattr(data, "m_grid_position", 0) or 0)
        if grid_final > 0:
            piloto.grid_position = grid_final

        piloto.result_reason = int(getattr(data, "m_result_reason", 0))

def atualizar_lapdata(pacote_lap):
    global _grid_travado
    print("Atualizando lapdata")
    from Bot.jogadores import JOGADORES
    from Bot.Session import SESSION

    session_type = int(getattr(SESSION, "m_session_type", 0) or 0)
    em_corrida = session_type in (0, 10, 11, 12, 15, 16, 17)

    for idx, lap in enumerate(pacote_lap.m_lap_data):
        if idx >= len(JOGADORES):
            continue

        piloto = JOGADORES[idx]
        result_status = int(getattr(lap, "m_result_status", 0) or 0)
        car_pos = int(getattr(lap, "m_car_position", 0) or 0)
        lap_num = int(getattr(lap, "m_current_lap_num", 0) or 0)

        # Amostras da melhor volta (grafico de volta comparada):
        # ao virar a volta, se ela foi a melhor, guarda as amostras.
        _volta_ant = getattr(piloto, '_amostra_volta', 0)
        if lap_num and _volta_ant and lap_num != _volta_ant:
            _tempo_volta = lap.m_last_lap_time_in_ms / 1000
            _amostras = getattr(piloto, '_amostras_atual', [])
            if _tempo_volta > 0 and len(_amostras) >= 50:
                _melhor = getattr(piloto, 'melhor_volta_amostras_tempo', 0)
                if not _melhor or _tempo_volta < _melhor:
                    piloto.melhor_volta_amostras = list(_amostras)
                    piloto.melhor_volta_amostras_tempo = _tempo_volta
                    piloto.melhor_volta_amostras_numero = _volta_ant
            piloto._amostras_atual = []
        piloto._amostra_volta = lap_num
        piloto.lap_distance = float(getattr(lap, "m_lap_distance", 0) or 0)

        piloto.lastLapTime = lap.m_last_lap_time_in_ms / 1000
        piloto.currentLapTime = lap.m_current_lap_time_in_ms / 1000
        piloto.position = car_pos
        piloto.current_lap_num = lap_num

        # Grid e capturado em conjunto, depois do loop (validacao abaixo).
        piloto._grid_candidato = int(getattr(lap, "m_grid_position", 0) or 0)
        piloto._result_status = result_status

        delta_ms = getattr(lap, "m_deltaToRaceLeaderMSPart", 65535)
        delta_min = getattr(lap, "m_deltaToRaceLeaderMinutesPart", 0)
        if delta_ms == 65535 or delta_min > 30:
            # Sem delta valido (ex.: ainda sem volta no treino). O jogo
            # manda sentinela nos minutos e isso virava gap de horas.
            piloto.delta_to_leader = "—"
        else:
            piloto.delta_to_leader = delta_min * 60 + (delta_ms / 1000)
        piloto.pit = lap.m_pit_status != 0

    # ── Trava do grid validada ─────────────────────────────────────
    # O m_grid_position chega inconsistente no comeco (dois P1, piloto
    # deslocado). So trava quando o conjunto inteiro estiver coerente:
    # todos os pilotos ativos com grid > 0 e nenhum numero repetido.
    if em_corrida and not _grid_travado:
        ativos = [p for p in JOGADORES if getattr(p, "_result_status", 0) in (2, 3)]
        candidatos = [getattr(p, "_grid_candidato", 0) for p in ativos]
        if (len(ativos) >= 2
                and all(g > 0 for g in candidatos)
                and len(set(candidatos)) == len(candidatos)):
            for p in ativos:
                p.grid_position = p._grid_candidato
            _grid_travado = True
            print(f"[Grid] travado com {len(ativos)} pilotos")


def atualizar_participantes(pacote_participantes):
    from Bot.jogadores import JOGADORES
    from utils.dictionnaries import teams_name_dictionary

    for idx, participante in enumerate(pacote_participantes.m_participants):
        piloto = JOGADORES[idx]
        try:
            raw = participante.m_name
            nome = raw.decode('utf-8', errors='replace').split('\x00')[0].strip()
            piloto.name = nome if nome else piloto.name
        except Exception:
            pass
        piloto.numero = participante.m_race_number
        piloto.m_team_id = participante.m_team_id
        piloto.m_my_team = participante.m_my_team
        piloto.m_ai_controlled = participante.m_ai_controlled

        team_id = participante.m_team_id
        if participante.m_my_team == 1:
            piloto.team_name = "My Team"
        else:
            piloto.team_name = teams_name_dictionary.get(team_id, f"Team {team_id}")
 # PRINT SIMPLES: EQUIPE + PILOTO
    for idx, participante in enumerate(pacote_participantes.m_participants):
        nome = participante.m_name.decode('utf-8', errors='replace').split('\x00')[0].strip()
        if not nome:
            continue

        team_id = participante.m_team_id
        if participante.m_my_team == 1:
            equipe = "My Team"
        else:
            equipe = teams_name_dictionary.get(team_id, f"Team {team_id}")

        print(f"{equipe} - {nome}")


def atualizar_car_status(pacote_status):
    from Bot.jogadores import JOGADORES
    from utils.dictionnaries import tyres_dictionnary
    for idx, status in enumerate(pacote_status.m_car_status_data):
        piloto = JOGADORES[idx]
        piloto.tyresAgeLaps = status.m_tyres_age_laps

        # ── Combustível (faltava ler isso do pacote) ────────────────────────
        piloto.fuel_in_tank = float(status.m_fuel_in_tank)
        piloto.fuel_remaining_laps = float(status.m_fuel_remaining_laps)
        piloto.fuel_mix = int(status.m_fuel_mix)

        # ── DRS (faltava ler isso do pacote) ─────────────────────────────────
        piloto.drs_allowed = int(status.m_drs_allowed)
        piloto.drs_activation_distance = int(status.m_drs_activation_distance)
        # ── ERS (faltava ler isso do pacote) ─────────────────────────────────
        piloto.ers_store_energy = float(status.m_ers_store_energy)
        piloto.ers_deploy_mode = int(status.m_ers_deploy_mode)
        # 🆕 ERS — energia recuperada/gasta nesta volta (pro recorder)
        piloto.ers_harvested_mguk = float(status.m_ers_harvested_this_lap_mguk)
        piloto.ers_harvested_mguh = float(status.m_ers_harvested_this_lap_mguh)
        piloto.ers_deployed_lap   = float(status.m_ers_deployed_this_lap)
        # CORREÇÃO (bug do pneu trocado): m_actual_tyre_compound NÃO é Soft/Medium/Hard.
        # Ele indica qual dos 5 compostos absolutos (C1-C5) está montado, e isso muda
        # de pista pra pista. Quem corresponde a Soft/Medium/Hard de fato é o composto
        # VISUAL (m_visual_tyre_compound) — é o que o próprio jogo mostra na tela.
        # O dicionário (16=Macio/17=Médio/18=Duro) foi feito pensando no visual; usar o
        # actual fazia o pneu salvo sair trocado em pistas que usam C1-C3 (Silverstone,
        # Spa, Monza, Suzuka...). Mantido fallback pro actual porque no modo F2 o
        # Soft/Medium/Hard vem por ali mesmo (códigos 11-15).
        composto_visual = status.m_visual_tyre_compound
        composto_real = status.m_actual_tyre_compound
        tipo_pneu = tyres_dictionnary.get(composto_visual)
        if tipo_pneu is None:
            tipo_pneu = tyres_dictionnary.get(composto_real, "Desconhecido")

        piloto.tyres = composto_visual if composto_visual in tyres_dictionnary else composto_real
        piloto.tyre_type = tipo_pneu

def atualizar_damage_data(pacote_danos):
    from Bot.jogadores import JOGADORES
    for idx, dano in enumerate(pacote_danos.m_car_damage_data):
        piloto = JOGADORES[idx]
      
        piloto.FrontLeftWingDamage = dano.m_front_left_wing_damage
        piloto.FrontRightWingDamage = dano.m_front_right_wing_damage
        piloto.rearWingDamage = dano.m_rear_wing_damage
        piloto.floorDamage = dano.m_floor_damage
        piloto.diffuserDamage = dano.m_diffuser_damage
        piloto.sidepodDamage = dano.m_sidepod_damage
        # F1 25: bolhas nos pneus (novo campo)
        piloto.tyre_wear     = list(dano.m_tyres_wear)   
        piloto.tyre_blisters = list(dano.m_tyre_blisters)
        piloto.tyre_damage   = list(dano.m_tyres_damage)  
        piloto.brakes_damage = list(dano.m_brakes_damage)      # desgaste dos freios  
           # [RL, RR, FL, FR] %
         # ── Falhas ──
        piloto.drsFault = dano.m_drs_fault
        piloto.ersFault = dano.m_ers_fault
        # ── Powertrain ──
        piloto.gearBoxDamage   = dano.m_gear_box_damage
        piloto.engineDamage    = dano.m_engine_damage
        piloto.engine_mguhwear = dano.m_engine_mguhwear
        piloto.engine_eswear   = dano.m_engine_eswear
        piloto.engine_cewear   = dano.m_engine_cewear
        piloto.engine_icewear  = dano.m_engine_icewear
        piloto.engine_mgukwear = dano.m_engine_mgukwear
        piloto.engine_tcwear   = dano.m_engine_tcwear
        piloto.engine_blown    = dano.m_engine_blown
        piloto.engine_seized   = dano.m_engine_seized


def atualizar_setores(pacote_setores_history):
    from Bot.jogadores import JOGADORES
    from utils.dictionnaries import tyres_dictionnary

    car_idx = getattr(pacote_setores_history, "m_car_idx", None)
    if car_idx is None or car_idx >= len(JOGADORES):
        return

    piloto = JOGADORES[car_idx]
    num_laps = getattr(pacote_setores_history, "m_num_laps", 0)
    lap_history = getattr(pacote_setores_history, "m_lap_history_data", [])

    novas_voltas = []

    for i in range(min(num_laps, len(lap_history))):
        lap = lap_history[i]

        s1_ms = getattr(lap, "m_sector1_time_in_ms", 0) or 0
        s2_ms = getattr(lap, "m_sector2_time_in_ms", 0) or 0
        s3_ms = getattr(lap, "m_sector3_time_in_ms", 0) or 0
        lap_ms = getattr(lap, "m_lap_time_in_ms", 0) or 0

        if lap_ms <= 0 and s1_ms <= 0 and s2_ms <= 0 and s3_ms <= 0:
            continue

        setores = [None, None, None]
        if s1_ms > 0:
            setores[0] = s1_ms / 1000.0
        if s2_ms > 0:
            setores[1] = s2_ms / 1000.0
        if s3_ms > 0:
            setores[2] = s3_ms / 1000.0

        if lap_ms > 0:
            tempo_total = lap_ms / 1000.0
        elif setores[0] is not None and setores[1] is not None and setores[2] is not None:
            tempo_total = setores[0] + setores[1] + setores[2]
        else:
            tempo_total = None

        novas_voltas.append({
            "volta": i + 1,
            "tempo_total": tempo_total,
            "setores": setores
        })

    piloto.todas_voltas_setores = novas_voltas

    num_stints = getattr(pacote_setores_history, "m_num_tyre_stints", 0)
    tyre_stints = getattr(pacote_setores_history, "m_tyre_stints_history_data", [])
    piloto.pneu_stints = []
    volta_inicio = 1

    for i in range(min(num_stints, len(tyre_stints))):
        stint = tyre_stints[i]
        volta_fim = getattr(stint, "m_end_lap", 255)
        if volta_fim == 255:
            volta_fim = num_laps if num_laps > 0 else volta_inicio
        total_voltas = max(0, volta_fim - volta_inicio + 1)

        composto_visual = getattr(stint, "m_tyre_visual_compound", None)
        composto_real = getattr(stint, "m_tyre_actual_compound", None)
        tipo_pneu = tyres_dictionnary.get(composto_visual)
        if tipo_pneu is None:
            tipo_pneu = tyres_dictionnary.get(composto_real, "Desconhecido")
        
        piloto.pneu_stints.append({
            "stint_numero": i + 1,
            "tipo_pneu": tipo_pneu,
            "composto_real": composto_real,
            "volta_inicio": volta_inicio,
            "volta_fim": volta_fim,
            "total_voltas": total_voltas
        })

        volta_inicio = volta_fim + 1


def atualizar_colisao(pacote_colisao):
    from Bot.jogadores import JOGADORES
    # F1 25: evento COLL — m_event_details.m_collision
    collision = getattr(pacote_colisao, "m_event_details", pacote_colisao)
    col = getattr(collision, "m_collision", collision)
    idx1 = col.m_vehicle1Idx
    idx2 = col.m_vehicle2Idx
    if idx1 < len(JOGADORES):
        piloto1 = JOGADORES[idx1]
        piloto1.colisao = True
        piloto1.colidiu_com = idx2
    if idx2 < len(JOGADORES):
        piloto2 = JOGADORES[idx2]
        piloto2.colisao = True
        piloto2.colidiu_com = idx1


def atualizar_ultrapassagem(pacote_ultrapassagem):
    from Bot.jogadores import JOGADORES

    idx1 = pacote_ultrapassagem.m_event_details.m_overtake.m_overtakingVehicleIdx
    idx2 = pacote_ultrapassagem.m_event_details.m_overtake.m_beingOvertakenVehicleIdx

    if idx1 >= len(JOGADORES) or idx2 >= len(JOGADORES):
        return

    piloto1 = JOGADORES[idx1]
    piloto2 = JOGADORES[idx2]

    volta_atual = getattr(piloto1, 'current_lap_num', 0)
    pos1 = getattr(piloto1, 'position', 0)
    pos2 = getattr(piloto2, 'position', 0)

    piloto1.ultrapassou = True
    piloto1.ultrapassou_idx = idx2
    piloto1.ultrapassou_nome = getattr(piloto2, 'name', f'Piloto {idx2}')

    piloto2.ultrapassado = True
    piloto2.ultrapassado_idx = idx1
    piloto2.ultrapassado_nome = getattr(piloto1, 'name', f'Piloto {idx1}')

    piloto1.total_ultrapassagens = getattr(piloto1, 'total_ultrapassagens', 0) + 1
    piloto2.total_ultrapassado = getattr(piloto2, 'total_ultrapassado', 0) + 1

    evento = {
        'volta': volta_atual,
        'ultrapassou_idx': idx1,
        'ultrapassou_nome': getattr(piloto1, 'name', f'Piloto {idx1}'),
        'ultrapassado_idx': idx2,
        'ultrapassado_nome': getattr(piloto2, 'name', f'Piloto {idx2}'),
        'pos_ultrapassou': pos1,
        'pos_ultrapassado': pos2,
        'timestamp': time.time(),
    }

    lider = JOGADORES[0]
    if not hasattr(lider, 'historico_ultrapassagens'):
        lider.historico_ultrapassagens = []
    lider.historico_ultrapassagens.append(evento)


_CAMPOS_ULTRAPASSAGEM = {
    'ultrapassou': False,
    'ultrapassado': False,
    'ultrapassou_idx': None,
    'ultrapassado_idx': None,
    'ultrapassou_nome': "",
    'ultrapassado_nome': "",
}


def resetar_flags_ultrapassagem():
    """Reseta os flags por-ciclo de ultrapassagem (histórico permanece intacto)"""
    from Bot.jogadores import JOGADORES
    for piloto in JOGADORES:
        for campo, valor in _CAMPOS_ULTRAPASSAGEM.items():
            setattr(piloto, campo, valor)


def atualizar_pit_stop_served(pacote_pit_stop_served):
    from Bot.jogadores import JOGADORES

    idx = pacote_pit_stop_served.m_event_details.m_stop_go_penalty_served.m_vehicle_idx

    if idx < len(JOGADORES):
        piloto = JOGADORES[idx]
        piloto.pit = False
        piloto.pit_stop = False
        piloto.pit_lap = None

        if not hasattr(piloto, 'pit_stops'):
            piloto.pit_stops = 0
        piloto.pit_stops += 1

        piloto.ultimo_pit_stop = {
            'volta': getattr(piloto, 'current_lap_num', 0),
            'tempo_parado': getattr(piloto, 'pit_stop_time', 0),
            'timestamp': time.time()
        }
# ═══════════════════════════════════════════════════════════════
# 🆕 FUNÇÃO DEDICADA EXCLUSIVAMENTE A PUNIÇÕES
# ═══════════════════════════════════════════════════════════════
def atualizar_penalidades(pacote_lap):
    from Bot.jogadores import JOGADORES

    for idx, lap in enumerate(pacote_lap.m_lap_data):
        if idx >= len(JOGADORES):
            continue
            
        piloto = JOGADORES[idx]

        # Valores atuais que vieram do jogo
        _pen_atual  = int(lap.m_penalties)
        _warn_atual = int(lap.m_total_warnings)

        # Valores anteriores guardados no objeto do piloto
        _pen_anterior  = int(getattr(piloto, 'punicao_time', 0))
        _warn_anterior = int(getattr(piloto, 'warnings', 0))

        # Garante que a lista existe
        if not hasattr(piloto, 'historico_penalidades'):
            piloto.historico_penalidades = []

        # 1. Detecta nova punição de tempo (ex: +3s)
        if _pen_atual > _pen_anterior:
            diff = _pen_atual - _pen_anterior
            print(f"🚨 {piloto.name} recebeu +{diff}s de Time Penalty!")
            
            piloto.historico_penalidades.append({
                'volta': getattr(piloto, 'current_lap_num', 0),
                'tipo_str': f'Time Penalty (+{diff}s)',
                'tipo_id': 4,
                'tempo': diff,
                'timestamp': time.time()
            })

        # 2. Detecta novo aviso (Warning)
        if _warn_atual > _warn_anterior:
            diff = _warn_atual - _warn_anterior
            print(f"⚠️ {piloto.name} recebeu +{diff} Aviso(s)!")
            
            piloto.historico_penalidades.append({
                'volta': getattr(piloto, 'current_lap_num', 0),
                'tipo_str': f'Warning (+{diff})',
                'tipo_id': 5,
                'tempo': 0,
                'timestamp': time.time()
            })

        # Atualiza o estado do piloto para a próxima checagem
        piloto.punicao_time = _pen_atual
        piloto.warnings = _warn_atual
        
        # Salva também os status de punições a cumprir (drive-through, stop-go)
        piloto.unserved_drive_through = int(lap.m_num_unserved_drive_through_pens)
        piloto.unserved_stop_go = int(lap.m_num_unserved_stop_go_pens)
        piloto.serve_pen_at_pit = bool(lap.m_pit_stop_should_serve_pen)