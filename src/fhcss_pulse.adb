with System;
with Interfaces; use Interfaces;
with Interfaces.C; use Interfaces.C;

package body Fhcss_Pulse with SPARK_Mode => Off is
   use type System.Address;

   type Pa_Sample_Spec is record
      Format   : int;
      Rate     : unsigned;
      Channels : unsigned_char;
   end record with Convention => C;

   type Pa_Buffer_Attr is record
      Maxlength : unsigned;
      Tlength   : unsigned;
      Prebuf    : unsigned;
      Minreq    : unsigned;
      Fragsize  : unsigned;
   end record with Convention => C;

   function Pa_Simple_New (Server, Name : System.Address;
                           Dir : int;
                           Dev, Stream_Name : System.Address;
                           SS : System.Address;
                           Map : System.Address;
                           Attr : System.Address;
                           Err : System.Address) return System.Address
     with Import, Convention => C, External_Name => "pa_simple_new";

   function Pa_Simple_Write (S : System.Address;
                             Data : System.Address;
                             Bytes : size_t;
                             Err : System.Address) return int
     with Import, Convention => C, External_Name => "pa_simple_write";

   function Pa_Simple_Read (S : System.Address;
                            Data : System.Address;
                            Bytes : size_t;
                            Err : System.Address) return int
     with Import, Convention => C, External_Name => "pa_simple_read";

   function Pa_Simple_Drain (S : System.Address;
                             Err : System.Address) return int
     with Import, Convention => C, External_Name => "pa_simple_drain";

   procedure Pa_Simple_Free (S : System.Address)
     with Import, Convention => C, External_Name => "pa_simple_free";

   PA_SAMPLE_S16LE    : constant int := 3;
   PA_STREAM_PLAYBACK : constant int := 1;
   PA_STREAM_RECORD   : constant int := 2;
   Chunk_Size         : constant := 4800;
   type PCM_Array is array (0 .. Chunk_Size - 1) of Integer_16;

   function To_PCM (F : Float; Gain : Float) return Integer_16 is
      R : Float := F * Gain;
      V : Integer;
   begin
      if R > 1.0 then
         R := 1.0;
      elsif R < -1.0 then
         R := -1.0;
      end if;
      V := Integer (R * 32767.0);
      if V > 32767 then
         V := 32767;
      elsif V < -32768 then
         V := -32768;
      end if;
      return Integer_16 (V);
   end To_PCM;

   procedure Play (Samples     : Sample_Array;
                   Device      : String := "";
                   Gain        : Float := 1.0;
                   Pre_Roll_Ms : Natural := 2000) is
      Err   : aliased int := 0;
      Name  : aliased char_array := To_C ("fhcss_modem");
      Desc  : aliased char_array := To_C ("FH-CSS transmit");
      Dev_C : aliased char_array := To_C (Device);
      Dev   : System.Address := System.Null_Address;
      SS    : aliased Pa_Sample_Spec :=
        (Format => PA_SAMPLE_S16LE, Rate => 48_000, Channels => 1);
      Attr  : aliased Pa_Buffer_Attr :=
        (Maxlength => 16#FFFF_FFFF#, Tlength => 48_000,
         Prebuf => 16#FFFF_FFFF#, Minreq => 16#FFFF_FFFF#,
         Fragsize => 16#FFFF_FFFF#);
      H     : System.Address;
      Raw   : aliased PCM_Array := (others => 0);
      Idx   : Natural := 0;
      Cnt   : Natural;
      Remaining : Natural;
   begin
      if Device'Length > 0 then
         Dev := Dev_C'Address;
      end if;
      H := Pa_Simple_New (System.Null_Address, Name'Address,
                          PA_STREAM_PLAYBACK, Dev,
                          Desc'Address, SS'Address, System.Null_Address,
                          Attr'Address, Err'Address);
      if H = System.Null_Address then
         H := Pa_Simple_New (System.Null_Address, Name'Address,
                             PA_STREAM_PLAYBACK, Dev,
                             Desc'Address, SS'Address, System.Null_Address,
                             System.Null_Address, Err'Address);
      end if;
      if H = System.Null_Address then
         raise Pulse_Error with
           "pa_simple_new(playback) failed, code" & int'Image (Err);
      end if;

      --  Silence lets a Bluetooth sink wake up before the frame.
      Remaining := Pre_Roll_Ms * 48;
      while Remaining > 0 loop
         Cnt := Natural'Min (Chunk_Size, Remaining);
         for J in 0 .. Cnt - 1 loop
            Raw (J) := 0;
         end loop;
         if Pa_Simple_Write (H, Raw'Address, size_t (2 * Cnt),
                              Err'Address) /= 0
         then
            Pa_Simple_Free (H);
            raise Pulse_Error with
              "pa_simple_write failed, code" & int'Image (Err);
         end if;
         Remaining := Remaining - Cnt;
      end loop;

      while Idx < Samples'Length loop
         Cnt := Natural'Min (Chunk_Size, Samples'Length - Idx);
         for J in 0 .. Cnt - 1 loop
            Raw (J) := To_PCM (Samples (Samples'First + Idx + J), Gain);
         end loop;
         if Pa_Simple_Write (H, Raw'Address, size_t (2 * Cnt),
                             Err'Address) /= 0
         then
            Pa_Simple_Free (H);
            raise Pulse_Error with
              "pa_simple_write failed, code" & int'Image (Err);
         end if;
         Idx := Idx + Cnt;
      end loop;
      if Pa_Simple_Drain (H, Err'Address) /= 0 then
         Pa_Simple_Free (H);
         raise Pulse_Error with
           "pa_simple_drain failed, code" & int'Image (Err);
      end if;
      Pa_Simple_Free (H);
   end Play;

   procedure Open_Record (Handle : out System.Address;
                          Device : String := "") is
      Err   : aliased int := 0;
      Name  : aliased char_array := To_C ("fhcss_modem");
      Desc  : aliased char_array := To_C ("FH-CSS receive");
      Dev_C : aliased char_array := To_C (Device);
      Dev   : System.Address := System.Null_Address;
      SS    : aliased Pa_Sample_Spec :=
        (Format => PA_SAMPLE_S16LE, Rate => 48_000, Channels => 1);
      Attr  : aliased Pa_Buffer_Attr :=
        (Maxlength => 16#FFFF_FFFF#, Tlength => 16#FFFF_FFFF#,
         Prebuf => 16#FFFF_FFFF#, Minreq => 16#FFFF_FFFF#,
         Fragsize => 4800);
   begin
      if Device'Length > 0 then
         Dev := Dev_C'Address;
      end if;
      Handle := Pa_Simple_New (System.Null_Address, Name'Address,
                               PA_STREAM_RECORD, Dev,
                               Desc'Address, SS'Address,
                               System.Null_Address, Attr'Address,
                               Err'Address);
      if Handle = System.Null_Address then
         Handle := Pa_Simple_New (System.Null_Address, Name'Address,
                                  PA_STREAM_RECORD, Dev,
                                  Desc'Address, SS'Address,
                                  System.Null_Address, System.Null_Address,
                                  Err'Address);
      end if;
      if Handle = System.Null_Address then
         raise Pulse_Error with
           "pa_simple_new(record) failed, code" & int'Image (Err);
      end if;
   end Open_Record;

   procedure Read_Record (Handle : System.Address;
                          Samples : out Sample_Array) is
      Err : aliased int := 0;
      Raw : aliased PCM_Array := (others => 0);
   begin
      if Samples'Length > Chunk_Size then
         raise Pulse_Error with "record chunk too large";
      end if;
      if Pa_Simple_Read (Handle, Raw'Address, size_t (2 * Samples'Length),
                         Err'Address) /= 0
      then
         raise Pulse_Error with
           "pa_simple_read failed, code" & int'Image (Err);
      end if;
      for J in Samples'Range loop
         Samples (J) := Float (Raw (J - Samples'First)) / 32768.0;
      end loop;
   end Read_Record;

   procedure Close (Handle : in out System.Address) is
   begin
      if Handle /= System.Null_Address then
         Pa_Simple_Free (Handle);
         Handle := System.Null_Address;
      end if;
   end Close;
end Fhcss_Pulse;
