--  PipeWire / PulseAudio simple API C bindings (non-SPARK wrapper).
with System;
with Fhcss_Types; use Fhcss_Types;

package Fhcss_Pulse with SPARK_Mode => Off is
   Pulse_Error : exception;

   procedure Play (Samples     : Sample_Array;
                   Device      : String := "";
                   Gain        : Float := 1.0;
                   Pre_Roll_Ms : Natural := 2000);
   procedure Open_Record (Handle : out System.Address;
                          Device : String := "");
   procedure Read_Record (Handle : System.Address; Samples : out Sample_Array);
   procedure Close (Handle : in out System.Address);
end Fhcss_Pulse;
