pragma SPARK_Mode (Off);

with Ada.Text_IO; use Ada.Text_IO;
with Ada.Command_Line; use Ada.Command_Line;
with Ada.Exceptions; use Ada.Exceptions;
with Ada.Strings.Unbounded; use Ada.Strings.Unbounded;
with Ada.Strings.Fixed;
with Ada.Numerics.Generic_Elementary_Functions;
with Ada.Streams; use Ada.Streams;
with Ada.Streams.Stream_IO;
with Interfaces; use Interfaces;
with System;
with Fhcss_Types; use Fhcss_Types;
with Fhcss_Framing;
with Fhcss_Dsp;
with Fhcss_Dsp_Fast;
with Fhcss_Dsp_Robust;
with Fhcss_Decoder;
with Fhcss_Decoder_Fast;
with Fhcss_Decoder_Robust;
with Fhcss_Levels;
with Fhcss_Wav;
with Fhcss_Pulse;

procedure Fhcss_Modem is
   package Math is new Ada.Numerics.Generic_Elementary_Functions
     (Long_Float);
   use type Ada.Streams.Stream_Element_Offset;
   use type Ada.Streams.Stream_Element;
   use type Fhcss_Decoder.Decoder_Mode;
   use type Fhcss_Decoder_Fast.Decoder_Mode;
   use type Fhcss_Decoder_Robust.Decoder_Mode;

   Seed    : Word16 := Default_Seed;
   Json    : Boolean := False;
   Profile : Profile_Id := Profile_Standard;

   procedure Print_Usage is
   begin
      Put_Line ("fhcss_modem - FH-CSS audible acoustic modem");
      Put_Line ("Usage: fhcss_modem [mode] [options]");
      Put_Line ("  --tx-text <text>   Modulate text (max 128 bytes)");
      Put_Line ("  --tx-file <path>   Modulate raw file bytes (max 128 bytes)");
      Put_Line ("  --out-wav <path>   Write modulated audio to a 48 kHz WAV");
      Put_Line ("  --play             Play modulated audio on the speaker");
      Put_Line ("  --play-device <n>  PulseAudio playback device (default system)");
      Put_Line ("  --record-device <n> PulseAudio capture device (default system)");
      Put_Line ("  --gain <0.1..2.0>  Playback gain (default 1.0)");
      Put_Line ("  --pre-roll <ms>    Playback silence before frame (default 2000)");
      Put_Line ("  --level-warnings   Emit input level warning status events");
      Put_Line ("  --rx-wav <path>    Decode packets from a WAV file");
      Put_Line ("  --listen           Listen on the microphone continuously");
      Put_Line ("  --seed <uint16>    Hopping PRNG seed (default 0xACE1)");
      Put_Line ("  --profile <name>   Modulation profile (default standard)");
      Put_Line ("                     standard: 32 ms, 3x1 kHz, 625-3625 Hz, 125 bit/s");
      Put_Line ("                     fast:     21.33 ms, 3x1.5 kHz, 656.25-5156.25 Hz, 187.5 bit/s");
      Put_Line ("                     robust:   64 ms, 3x500 Hz, 625-2125 Hz, 62.5 bit/s (slow)");
      Put_Line ("  --json             Emit JSON events on stdout");
      Put_Line ("  --help             Show this help");
   end Print_Usage;

   function Trimmed_Image (V : Natural) return String is
   begin
      return Ada.Strings.Fixed.Trim (Natural'Image (V), Ada.Strings.Left);
   end Trimmed_Image;

   function Format_2 (X : Long_Float) return String is
      Neg    : constant Boolean := X < 0.0;
      A      : constant Long_Float := abs X;
      Scaled : constant Long_Long_Integer :=
        Long_Long_Integer (A * 100.0 + 0.5);
      Whole  : constant Long_Long_Integer := Scaled / 100;
      Frac   : constant Long_Long_Integer := Scaled mod 100;
      W      : constant String :=
        Ada.Strings.Fixed.Trim (Long_Long_Integer'Image (Whole),
                                Ada.Strings.Left);
      F      : constant String :=
        Ada.Strings.Fixed.Trim (Long_Long_Integer'Image (Frac),
                                Ada.Strings.Left);
   begin
      return (if Neg then "-" else "") & W & "."
        & (if Frac < 10 then "0" & F else F);
   end Format_2;

   function Ratio_To_Db (R : Float) return Long_Float is
   begin
      if R <= 0.0 then
         return 0.0;
      end if;
      return 10.0 * Math.Log (Long_Float (R), 10.0);
   end Ratio_To_Db;

   function Json_Escape (Data : Byte_Array; Len : Natural) return String is
      Hex : constant String := "0123456789abcdef";
      R   : Unbounded_String := Null_Unbounded_String;
      B   : Natural;
   begin
      for I in 0 .. Len - 1 loop
         B := Natural (Data (Data'First + I));
         if B = 34 then
            Append (R, "\""");
         elsif B = 92 then
            Append (R, "\\");
         elsif B >= 32 and then B <= 126 then
            Append (R, Character'Val (B));
         else
            Append (R, "\u00" & Hex (B / 16 + 1) & Hex (B mod 16 + 1));
         end if;
      end loop;
      return To_String (R);
   end Json_Escape;

   function Hex_String (Data : Byte_Array; Len : Natural) return String is
      Hex : constant String := "0123456789abcdef";
      R   : String (1 .. 2 * Len);
      B   : Natural;
   begin
      for I in 0 .. Len - 1 loop
         B := Natural (Data (Data'First + I));
         R (2 * I + 1) := Hex (B / 16 + 1);
         R (2 * I + 2) := Hex (B mod 16 + 1);
      end loop;
      return R;
   end Hex_String;

   procedure Emit_Status (Msg : String) is
   begin
      if Json then
         Put_Line ("{""type"": ""status"", ""msg"": """ & Msg & """}");
      else
         Put_Line (Standard_Error, "[fhcss_modem] " & Msg);
      end if;
      Ada.Text_IO.Flush (Standard_Output);
   end Emit_Status;

   procedure Emit_Rx (Data : Byte_Array; Len : Natural;
                      Snr_Db : Long_Float; Corrected : Natural) is
   begin
      if Json then
         Put_Line ("{""type"": ""rx"", ""payload"": """
                   & Json_Escape (Data, Len)
                   & """, ""snr"": " & Format_2 (Snr_Db)
                   & ", ""fec_corrected"": " & Trimmed_Image (Corrected)
                   & ", ""bytes"": " & Trimmed_Image (Len)
                   & ", ""payload_hex"": """
                   & Hex_String (Data, Len) & """}");
      else
         for I in 0 .. Len - 1 loop
            Put (Character'Val (Natural (Data (Data'First + I))));
         end loop;
         New_Line;
      end if;
      Ada.Text_IO.Flush (Standard_Output);
   end Emit_Rx;

   procedure Emit_Event (E : Fhcss_Decoder.Decoder_Event) is
   begin
      case E.Kind is
         when Fhcss_Decoder.Rx_Payload =>
            Emit_Rx (E.Payload, E.Payload_Len,
                     Ratio_To_Db (E.Snr_Ratio), E.Corrected);
         when Fhcss_Decoder.Status_Event =>
            case E.Status is
               when Fhcss_Decoder.Status_Locked =>
                  Emit_Status ("PREAMBLE LOCKED");
               when Fhcss_Decoder.Status_Header_Error =>
                  Emit_Status ("header CRC error");
               when Fhcss_Decoder.Status_Crc_Error =>
                  Emit_Status ("payload CRC error");
            end case;
      end case;
   end Emit_Event;

   procedure Emit_Event (E : Fhcss_Decoder_Fast.Decoder_Event) is
   begin
      case E.Kind is
         when Fhcss_Decoder_Fast.Rx_Payload =>
            Emit_Rx (E.Payload, E.Payload_Len,
                     Ratio_To_Db (E.Snr_Ratio), E.Corrected);
         when Fhcss_Decoder_Fast.Status_Event =>
            case E.Status is
               when Fhcss_Decoder_Fast.Status_Locked =>
                  Emit_Status ("PREAMBLE LOCKED");
               when Fhcss_Decoder_Fast.Status_Header_Error =>
                  Emit_Status ("header CRC error");
               when Fhcss_Decoder_Fast.Status_Crc_Error =>
                  Emit_Status ("payload CRC error");
            end case;
      end case;
   end Emit_Event;

   procedure Emit_Event (E : Fhcss_Decoder_Robust.Decoder_Event) is
   begin
      case E.Kind is
         when Fhcss_Decoder_Robust.Rx_Payload =>
            Emit_Rx (E.Payload, E.Payload_Len,
                     Ratio_To_Db (E.Snr_Ratio), E.Corrected);
         when Fhcss_Decoder_Robust.Status_Event =>
            case E.Status is
               when Fhcss_Decoder_Robust.Status_Locked =>
                  Emit_Status ("PREAMBLE LOCKED");
               when Fhcss_Decoder_Robust.Status_Header_Error =>
                  Emit_Status ("header CRC error");
               when Fhcss_Decoder_Robust.Status_Crc_Error =>
                  Emit_Status ("payload CRC error");
            end case;
      end case;
   end Emit_Event;

   function Mode_Name (M : Fhcss_Decoder.Decoder_Mode) return String is
   begin
      case M is
         when Fhcss_Decoder.Searching =>
            return "searching";
         when Fhcss_Decoder.Receiving_Header =>
            return "header";
         when Fhcss_Decoder.Receiving_Payload =>
            return "payload";
      end case;
   end Mode_Name;

   function Mode_Name (M : Fhcss_Decoder_Fast.Decoder_Mode) return String is
   begin
      case M is
         when Fhcss_Decoder_Fast.Searching =>
            return "searching";
         when Fhcss_Decoder_Fast.Receiving_Header =>
            return "header";
         when Fhcss_Decoder_Fast.Receiving_Payload =>
            return "payload";
      end case;
   end Mode_Name;

   function Mode_Name (M : Fhcss_Decoder_Robust.Decoder_Mode) return String is
   begin
      case M is
         when Fhcss_Decoder_Robust.Searching =>
            return "searching";
         when Fhcss_Decoder_Robust.Receiving_Header =>
            return "header";
         when Fhcss_Decoder_Robust.Receiving_Payload =>
            return "payload";
      end case;
   end Mode_Name;

   function Profile_Samples (P : Profile_Id) return Natural is
   begin
      case P is
         when Profile_Standard => return Symbol_Samples;
         when Profile_Fast     => return Fhcss_Dsp_Fast.Fast_Symbol_Samples;
         when Profile_Robust   => return Fhcss_Dsp_Robust.Robust_Symbol_Samples;
      end case;
   end Profile_Samples;

   procedure Emit_Levels_Values (State_Txt : String;
                                 Has_Channel : Boolean;
                                 Channel : Natural;
                                 Has_Snr : Boolean;
                                 Snr_Db : Long_Float;
                                 Levels : Fhcss_Levels.Level_Array;
                                 Rms_Db : Long_Float;
                                 Peak_Db : Long_Float) is
      Ch_Txt  : Unbounded_String := To_Unbounded_String ("null");
      Snr_Txt : Unbounded_String := To_Unbounded_String ("null");
      L_Txt   : Unbounded_String := Null_Unbounded_String;
   begin
      if not Json then
         return;
      end if;
      if Has_Channel then
         Ch_Txt := To_Unbounded_String (Trimmed_Image (Channel));
      end if;
      if Has_Snr then
         Snr_Txt := To_Unbounded_String (Format_2 (Snr_Db));
      end if;
      for C in Channel_Index loop
         if C > 0 then
            Append (L_Txt, ", ");
         end if;
         Append (L_Txt, Format_2 (Levels (C)));
      end loop;
      Put_Line ("{""type"": ""levels"", ""state"": """ & State_Txt
                & """, ""channel"": " & To_String (Ch_Txt)
                & ", ""snr"": " & To_String (Snr_Txt)
                & ", ""rms"": " & Format_2 (Rms_Db)
                & ", ""peak"": " & Format_2 (Peak_Db)
                & ", ""levels"": [" & To_String (L_Txt) & "]}");
      Ada.Text_IO.Flush (Standard_Output);
   end Emit_Levels_Values;

   procedure Emit_Levels (State   : Fhcss_Decoder.Decoder_State;
                          Levels  : Fhcss_Levels.Level_Array;
                          Rms_Db  : Long_Float;
                          Peak_Db : Long_Float) is
      In_Transfer : constant Boolean :=
        State.Mode = Fhcss_Decoder.Receiving_Header
        or else State.Mode = Fhcss_Decoder.Receiving_Payload;
      Has_Snr : constant Boolean := State.Snr_Count > 0;
      Snr_Db  : Long_Float := 0.0;
   begin
      if Has_Snr then
         Snr_Db := Ratio_To_Db (State.Snr_Sum / Float (State.Snr_Count));
      end if;
      Emit_Levels_Values (Mode_Name (State.Mode), In_Transfer,
                          Natural (State.Hop.Prev), Has_Snr, Snr_Db,
                          Levels, Rms_Db, Peak_Db);
   end Emit_Levels;

   procedure Emit_Levels (State   : Fhcss_Decoder_Fast.Decoder_State;
                          Levels  : Fhcss_Levels.Level_Array;
                          Rms_Db  : Long_Float;
                          Peak_Db : Long_Float) is
      In_Transfer : constant Boolean :=
        State.Mode = Fhcss_Decoder_Fast.Receiving_Header
        or else State.Mode = Fhcss_Decoder_Fast.Receiving_Payload;
      Has_Snr : constant Boolean := State.Snr_Count > 0;
      Snr_Db  : Long_Float := 0.0;
   begin
      if Has_Snr then
         Snr_Db := Ratio_To_Db (State.Snr_Sum / Float (State.Snr_Count));
      end if;
      Emit_Levels_Values (Mode_Name (State.Mode), In_Transfer,
                          Natural (State.Hop.Prev), Has_Snr, Snr_Db,
                          Levels, Rms_Db, Peak_Db);
   end Emit_Levels;

   procedure Emit_Levels (State   : Fhcss_Decoder_Robust.Decoder_State;
                          Levels  : Fhcss_Levels.Level_Array;
                          Rms_Db  : Long_Float;
                          Peak_Db : Long_Float) is
      In_Transfer : constant Boolean :=
        State.Mode = Fhcss_Decoder_Robust.Receiving_Header
        or else State.Mode = Fhcss_Decoder_Robust.Receiving_Payload;
      Has_Snr : constant Boolean := State.Snr_Count > 0;
      Snr_Db  : Long_Float := 0.0;
   begin
      if Has_Snr then
         Snr_Db := Ratio_To_Db (State.Snr_Sum / Float (State.Snr_Count));
      end if;
      Emit_Levels_Values (Mode_Name (State.Mode), In_Transfer,
                          Natural (State.Hop.Prev), Has_Snr, Snr_Db,
                          Levels, Rms_Db, Peak_Db);
   end Emit_Levels;

   function Parse_Profile (S : String) return Profile_Id is
   begin
      if S = "standard" then
         return Profile_Standard;
      elsif S = "fast" then
         return Profile_Fast;
      elsif S = "robust" or else S = "slow" then
         return Profile_Robust;
      else
         raise Program_Error with "unknown profile: " & S;
      end if;
   end Parse_Profile;

   function Parse_Natural_Value (S     : String;
                                  Min_V : Natural;
                                  Max_V : Natural;
                                  Name  : String) return Natural is
      V : Natural := 0;
      D : Natural;
   begin
      if S'Length = 0 then
         raise Program_Error with "empty " & Name;
      end if;
      for C of S loop
         if C not in '0' .. '9' then
            raise Program_Error with "invalid " & Name;
         end if;
         D := Character'Pos (C) - Character'Pos ('0');
         if V > (Max_V - D) / 10 then
            raise Program_Error with Name & " out of range";
         end if;
         V := V * 10 + D;
      end loop;
      if V < Min_V or else V > Max_V then
         raise Program_Error with Name & " out of range";
      end if;
      return V;
   end Parse_Natural_Value;

   function Parse_Gain (S : String) return Float is
      V         : Long_Float := 0.0;
      Scale     : Long_Float := 0.1;
      Seen_Dot  : Boolean := False;
      Seen_Digit : Boolean := False;
   begin
      if S'Length = 0 then
         raise Program_Error with "empty gain";
      end if;
      for C of S loop
         if C = '.' and then not Seen_Dot then
            Seen_Dot := True;
         elsif C in '0' .. '9' then
            Seen_Digit := True;
            if Seen_Dot then
               V := V + Long_Float (Character'Pos (C) - Character'Pos ('0'))
                 * Scale;
               Scale := Scale / 10.0;
            else
               V := V * 10.0
                 + Long_Float (Character'Pos (C) - Character'Pos ('0'));
            end if;
         else
            raise Program_Error with "invalid gain";
         end if;
      end loop;
      if not Seen_Digit or else V < 0.1 or else V > 2.0 then
         raise Program_Error with "gain must be between 0.1 and 2.0";
      end if;
      return Float (V);
   end Parse_Gain;

   function Parse_Seed (S : String) return Word16 is
      V : Natural := 0;
      K : Natural;
   begin
      if S'Length = 0 then
         raise Program_Error with "empty seed";
      end if;
      if S'Length >= 2 and then S (S'First) = '0'
        and then (S (S'First + 1) = 'x' or else S (S'First + 1) = 'X')
      then
         K := S'First + 2;
         if K > S'Last then
            raise Program_Error with "invalid hex seed";
         end if;
         while K <= S'Last loop
            if S (K) in '0' .. '9' then
               V := V * 16 + Character'Pos (S (K)) - Character'Pos ('0');
            elsif S (K) in 'a' .. 'f' then
               V := V * 16 + 10 + Character'Pos (S (K))
                 - Character'Pos ('a');
            elsif S (K) in 'A' .. 'F' then
               V := V * 16 + 10 + Character'Pos (S (K))
                 - Character'Pos ('A');
            else
               raise Program_Error with "invalid hex seed digit";
            end if;
            if V > 65535 then
               raise Program_Error with "seed exceeds 16 bits";
            end if;
            K := K + 1;
         end loop;
      else
         for C of S loop
            if C not in '0' .. '9' then
               raise Program_Error with "invalid decimal seed digit";
            end if;
            V := V * 10 + Character'Pos (C) - Character'Pos ('0');
            if V > 65535 then
               raise Program_Error with "seed exceeds 16 bits";
            end if;
         end loop;
      end if;
      return Word16 (V);
   end Parse_Seed;

   procedure Load_File (Path : String; Buf : out Byte_Array;
                        Len : out Natural) is
      package SIO renames Ada.Streams.Stream_IO;
      F    : SIO.File_Type;
      Raw  : Stream_Element_Array (0 .. Max_Payload - 1);
      Last : Stream_Element_Offset;
      Sz   : Stream_Element_Offset;
   begin
      Len := 0;
      SIO.Open (F, SIO.In_File, Path);
      begin
         Sz := Stream_Element_Offset (SIO.Size (F));
         if Sz = 0 then
            SIO.Close (F);
            raise Program_Error with "input file is empty";
         end if;
         if Sz > Stream_Element_Offset (Max_Payload) then
            SIO.Close (F);
            raise Program_Error with "input file exceeds 128 bytes";
         end if;
         SIO.Read (F, Raw (0 .. Sz - 1), Last);
         SIO.Close (F);
         Len := Natural (Last) + 1;
         for I in 0 .. Len - 1 loop
            Buf (I) := Byte (Raw (Stream_Element_Offset (I)));
         end loop;
      exception
         when others =>
            if SIO.Is_Open (F) then
               SIO.Close (F);
            end if;
            raise;
      end;
   end Load_File;

   procedure Do_Tx (Has_Text : Boolean; Text : Unbounded_String;
                    File_Path : Unbounded_String;
                    Out_Wav : Unbounded_String;
                    Play_Flag : Boolean;
                    Play_Dev : Unbounded_String;
                    Gain : Float;
                    Pre_Roll_Ms : Natural) is
      Payload : Byte_Array (0 .. Max_Payload - 1) := (others => 0);
      Len     : Natural := 0;
      Frame   : Frame_Plan;
      Count   : Frame_Count;
      N_Samp  : Natural;
      Samples : Fhcss_Wav.Sample_Access := null;
      S       : constant String := To_String (Text);
   begin
      if Has_Text then
         if S'Length = 0 then
            raise Program_Error with "text payload is empty";
         end if;
         if S'Length > Max_Payload then
            raise Program_Error with "text payload exceeds 128 bytes";
         end if;
         Len := S'Length;
         for I in 0 .. Len - 1 loop
            Payload (I) := Byte (Character'Pos (S (S'First + I)));
         end loop;
      else
         Load_File (To_String (File_Path), Payload, Len);
      end if;

      Fhcss_Framing.Build_Frame
        (Payload (0 .. Len - 1), Seed, Frame, Count);
      case Profile is
         when Profile_Standard =>
            N_Samp := Count * Symbol_Samples;
            Samples := new Sample_Array (0 .. N_Samp - 1);
            Samples.all := (others => 0.0);
            Fhcss_Dsp.Synthesize_Frame (Frame, Count, Samples.all);
         when Profile_Fast =>
            N_Samp := Count * Fhcss_Dsp_Fast.Fast_Symbol_Samples;
            Samples := new Sample_Array (0 .. N_Samp - 1);
            Samples.all := (others => 0.0);
            Fhcss_Dsp_Fast.Synthesize_Frame (Frame, Count, Samples.all);
         when Profile_Robust =>
            N_Samp := Count * Fhcss_Dsp_Robust.Robust_Symbol_Samples;
            Samples := new Sample_Array (0 .. N_Samp - 1);
            Samples.all := (others => 0.0);
            Fhcss_Dsp_Robust.Synthesize_Frame (Frame, Count, Samples.all);
      end case;

      if Length (Out_Wav) > 0 then
         Fhcss_Wav.Write_Wav (To_String (Out_Wav), Samples.all);
         Emit_Status ("wav written");
      end if;
      if Play_Flag then
         Emit_Status ("transmitting");
         Fhcss_Pulse.Play (Samples.all, To_String (Play_Dev), Gain, Pre_Roll_Ms);
         Emit_Status ("playback complete");
      end if;
      Fhcss_Wav.Free (Samples);
   end Do_Tx;

   procedure Do_Rx_Wav_Standard (Samples : Fhcss_Wav.Sample_Access) is
      State       : Fhcss_Decoder.Decoder_State;
      Events      : Fhcss_Decoder.Event_Array;
      Event_Count : Natural;
      Pos         : Natural := 0;
      Chunk       : Sample_Array (0 .. Fhcss_Decoder.Feed_Chunk_Max - 1)
        := (others => 0.0);
      N           : Natural;
   begin
      Fhcss_Decoder.Init (State, Seed);
      while Pos < Samples'Length loop
         N := Natural'Min (Fhcss_Decoder.Feed_Chunk_Max,
                           Samples'Length - Pos);
         for J in 0 .. N - 1 loop
            Chunk (J) := Samples (Pos + J);
         end loop;
         Fhcss_Decoder.Feed (State, Chunk (0 .. N - 1),
                             Events, Event_Count);
         for E in 1 .. Event_Count loop
            Emit_Event (Events (E));
         end loop;
         Pos := Pos + N;
      end loop;
   end Do_Rx_Wav_Standard;

   procedure Do_Rx_Wav_Fast (Samples : Fhcss_Wav.Sample_Access) is
      State       : Fhcss_Decoder_Fast.Decoder_State;
      Events      : Fhcss_Decoder_Fast.Event_Array;
      Event_Count : Natural;
      Pos         : Natural := 0;
      Chunk       : Sample_Array (0 .. Fhcss_Decoder_Fast.Feed_Chunk_Max - 1)
        := (others => 0.0);
      N           : Natural;
   begin
      Fhcss_Decoder_Fast.Init (State, Seed);
      while Pos < Samples'Length loop
         N := Natural'Min (Fhcss_Decoder_Fast.Feed_Chunk_Max,
                           Samples'Length - Pos);
         for J in 0 .. N - 1 loop
            Chunk (J) := Samples (Pos + J);
         end loop;
         Fhcss_Decoder_Fast.Feed (State, Chunk (0 .. N - 1),
                                  Events, Event_Count);
         for E in 1 .. Event_Count loop
            Emit_Event (Events (E));
         end loop;
         Pos := Pos + N;
      end loop;
   end Do_Rx_Wav_Fast;

   procedure Do_Rx_Wav_Robust (Samples : Fhcss_Wav.Sample_Access) is
      State       : Fhcss_Decoder_Robust.Decoder_State;
      Events      : Fhcss_Decoder_Robust.Event_Array;
      Event_Count : Natural;
      Pos         : Natural := 0;
      Chunk       : Sample_Array (0 .. Fhcss_Decoder_Robust.Feed_Chunk_Max - 1)
        := (others => 0.0);
      N           : Natural;
   begin
      Fhcss_Decoder_Robust.Init (State, Seed);
      while Pos < Samples'Length loop
         N := Natural'Min (Fhcss_Decoder_Robust.Feed_Chunk_Max,
                           Samples'Length - Pos);
         for J in 0 .. N - 1 loop
            Chunk (J) := Samples (Pos + J);
         end loop;
         Fhcss_Decoder_Robust.Feed (State, Chunk (0 .. N - 1),
                                    Events, Event_Count);
         for E in 1 .. Event_Count loop
            Emit_Event (Events (E));
         end loop;
         Pos := Pos + N;
      end loop;
   end Do_Rx_Wav_Robust;

   procedure Do_Rx_Wav (Path : String) is
      Samples : Fhcss_Wav.Sample_Access := null;
   begin
      Fhcss_Wav.Read_Wav (Path, Samples);
      case Profile is
         when Profile_Standard => Do_Rx_Wav_Standard (Samples);
         when Profile_Fast     => Do_Rx_Wav_Fast (Samples);
         when Profile_Robust   => Do_Rx_Wav_Robust (Samples);
      end case;
      Emit_Status ("rx complete");
      Fhcss_Wav.Free (Samples);
   end Do_Rx_Wav;

   procedure Do_Listen (Record_Dev : Unbounded_String;
                        Warn_Levels : Boolean) is
      State_Std   : Fhcss_Decoder.Decoder_State;
      State_Fast  : Fhcss_Decoder_Fast.Decoder_State;
      State_Robust : Fhcss_Decoder_Robust.Decoder_State;
      Events_Std  : Fhcss_Decoder.Event_Array;
      Events_Fast : Fhcss_Decoder_Fast.Event_Array;
      Events_Rob  : Fhcss_Decoder_Robust.Event_Array;
      Event_Count : Natural;
      Handle      : System.Address := System.Null_Address;
      Chunk       : Sample_Array (0 .. Fhcss_Decoder.Feed_Chunk_Max - 1)
        := (others => 0.0);
      Chunk_Count : Natural := 0;
      Levels      : Fhcss_Levels.Level_Array;
      Rms_Db      : Long_Float;
      Peak_Db     : Long_Float;
      N_Level     : Natural;
      Last_Warn   : Natural := 0;
   begin
      Fhcss_Pulse.Open_Record (Handle, To_String (Record_Dev));
      case Profile is
         when Profile_Standard => Fhcss_Decoder.Init (State_Std, Seed);
         when Profile_Fast     => Fhcss_Decoder_Fast.Init (State_Fast, Seed);
         when Profile_Robust   => Fhcss_Decoder_Robust.Init (State_Robust, Seed);
      end case;
      Emit_Status ("listening");
      loop
         Fhcss_Pulse.Read_Record (Handle, Chunk);
         case Profile is
            when Profile_Standard =>
               Fhcss_Decoder.Feed (State_Std, Chunk, Events_Std, Event_Count);
               for E in 1 .. Event_Count loop
                  Emit_Event (Events_Std (E));
               end loop;
            when Profile_Fast =>
               Fhcss_Decoder_Fast.Feed
                 (State_Fast, Chunk, Events_Fast, Event_Count);
               for E in 1 .. Event_Count loop
                  Emit_Event (Events_Fast (E));
               end loop;
            when Profile_Robust =>
               Fhcss_Decoder_Robust.Feed
                 (State_Robust, Chunk, Events_Rob, Event_Count);
               for E in 1 .. Event_Count loop
                  Emit_Event (Events_Rob (E));
               end loop;
         end case;
         Chunk_Count := Chunk_Count + 1;
         if Chunk_Count = 1 or else Chunk_Count mod 2 = 0 then
            N_Level := Profile_Samples (Profile);
            Fhcss_Levels.Measure
              (Profile,
               Chunk (Fhcss_Decoder.Feed_Chunk_Max - N_Level
                      .. Fhcss_Decoder.Feed_Chunk_Max - 1),
               Levels, Rms_Db, Peak_Db);
            case Profile is
               when Profile_Standard =>
                  Emit_Levels (State_Std, Levels, Rms_Db, Peak_Db);
               when Profile_Fast =>
                  Emit_Levels (State_Fast, Levels, Rms_Db, Peak_Db);
               when Profile_Robust =>
                  Emit_Levels (State_Robust, Levels, Rms_Db, Peak_Db);
            end case;
            if Warn_Levels then
               if Peak_Db >= -1.0 then
                  if Last_Warn /= 1 then
                     Emit_Status
                       ("level warning: input peak " & Format_2 (Peak_Db)
                        & " dBFS near clipping; lower microphone gain");
                     Last_Warn := 1;
                  end if;
               elsif Rms_Db <= -55.0 and then Peak_Db >= -50.0 then
                  if Last_Warn /= 2 then
                     Emit_Status
                       ("level warning: input RMS " & Format_2 (Rms_Db)
                        & " dBFS is low; raise microphone gain or volume");
                     Last_Warn := 2;
                  end if;
               else
                  Last_Warn := 0;
               end if;
            end if;
         end if;
      end loop;
   end Do_Listen;

   Has_Tx_Text : Boolean := False;
   Has_Tx_File : Boolean := False;
   Tx_Text     : Unbounded_String := Null_Unbounded_String;
   Tx_File     : Unbounded_String := Null_Unbounded_String;
   Out_Wav     : Unbounded_String := Null_Unbounded_String;
   Rx_Wav      : Unbounded_String := Null_Unbounded_String;
   Play_Flag   : Boolean := False;
   Listen_Flag : Boolean := False;
   Play_Dev    : Unbounded_String := Null_Unbounded_String;
   Record_Dev  : Unbounded_String := Null_Unbounded_String;
   Gain        : Float := 1.0;
   Pre_Roll_Ms : Natural := 2000;
   Warn_Levels : Boolean := False;
   I           : Positive := 1;
   Tx_Mode     : Boolean;
   Rx_Mode     : Boolean;
begin
   while I <= Argument_Count loop
      declare
         A : constant String := Argument (I);
      begin
         if A = "--tx-text" then
            if I = Argument_Count then
               raise Program_Error with "--tx-text needs a value";
            end if;
            I := I + 1;
            Tx_Text := To_Unbounded_String (Argument (I));
            Has_Tx_Text := True;
         elsif A = "--tx-file" then
            if I = Argument_Count then
               raise Program_Error with "--tx-file needs a value";
            end if;
            I := I + 1;
            Tx_File := To_Unbounded_String (Argument (I));
            Has_Tx_File := True;
         elsif A = "--out-wav" then
            if I = Argument_Count then
               raise Program_Error with "--out-wav needs a value";
            end if;
            I := I + 1;
            Out_Wav := To_Unbounded_String (Argument (I));
         elsif A = "--rx-wav" then
            if I = Argument_Count then
               raise Program_Error with "--rx-wav needs a value";
            end if;
            I := I + 1;
            Rx_Wav := To_Unbounded_String (Argument (I));
         elsif A = "--seed" then
            if I = Argument_Count then
               raise Program_Error with "--seed needs a value";
            end if;
            I := I + 1;
            Seed := Parse_Seed (Argument (I));
         elsif A = "--profile" then
            if I = Argument_Count then
               raise Program_Error with "--profile needs a value";
            end if;
            I := I + 1;
            Profile := Parse_Profile (Argument (I));
         elsif A = "--play" then
            Play_Flag := True;
         elsif A = "--play-device" then
            if I = Argument_Count then
               raise Program_Error with "--play-device needs a value";
            end if;
            I := I + 1;
            Play_Dev := To_Unbounded_String (Argument (I));
         elsif A = "--record-device" then
            if I = Argument_Count then
               raise Program_Error with "--record-device needs a value";
            end if;
            I := I + 1;
            Record_Dev := To_Unbounded_String (Argument (I));
         elsif A = "--gain" then
            if I = Argument_Count then
               raise Program_Error with "--gain needs a value";
            end if;
            I := I + 1;
            Gain := Parse_Gain (Argument (I));
         elsif A = "--pre-roll" then
            if I = Argument_Count then
               raise Program_Error with "--pre-roll needs a value";
            end if;
            I := I + 1;
            Pre_Roll_Ms := Parse_Natural_Value
              (Argument (I), 0, 5000, "pre-roll");
         elsif A = "--level-warnings" then
            Warn_Levels := True;
         elsif A = "--listen" then
            Listen_Flag := True;
         elsif A = "--json" then
            Json := True;
         elsif A = "--help" or else A = "-h" then
            Print_Usage;
            return;
         else
            raise Program_Error with "unknown option: " & A;
         end if;
      end;
      I := I + 1;
   end loop;

   if Has_Tx_Text and Has_Tx_File then
      raise Program_Error with "use only one of --tx-text and --tx-file";
   end if;
   Tx_Mode := Has_Tx_Text or Has_Tx_File;
   Rx_Mode := Length (Rx_Wav) > 0 or Listen_Flag;
   if Length (Rx_Wav) > 0 and Listen_Flag then
      raise Program_Error with "use only one of --rx-wav and --listen";
   end if;
   if Tx_Mode and Rx_Mode then
      raise Program_Error with "cannot transmit and receive together";
   end if;
   if not Tx_Mode and not Rx_Mode then
      Print_Usage;
      raise Program_Error with "no mode selected";
   end if;
   if Tx_Mode and not (Play_Flag or Length (Out_Wav) > 0) then
      raise Program_Error with "transmit needs --out-wav or --play";
   end if;

   if Tx_Mode then
      Do_Tx (Has_Tx_Text, Tx_Text, Tx_File, Out_Wav, Play_Flag,
             Play_Dev, Gain, Pre_Roll_Ms);
   elsif Listen_Flag then
      Do_Listen (Record_Dev, Warn_Levels);
   else
      Do_Rx_Wav (To_String (Rx_Wav));
   end if;
exception
   when E : others =>
      if Exception_Message (E)'Length > 0 then
         Put_Line (Standard_Error, "fhcss_modem: " & Exception_Message (E));
      else
         Put_Line (Standard_Error, "fhcss_modem: " & Exception_Name (E));
      end if;
      Set_Exit_Status (Failure);
end Fhcss_Modem;
