--  PipeWire / PulseAudio simple API C bindings (non-SPARK wrapper).
with System;
with Fhcss_Types; use Fhcss_Types;

package Fhcss_Pulse with SPARK_Mode => Off is
   Pulse_Error : exception;

   procedure Play (Samples : Sample_Array);
   procedure Open_Record (Handle : out System.Address);
   procedure Read_Record (Handle : System.Address; Samples : out Sample_Array);
   procedure Close (Handle : in out System.Address);
end Fhcss_Pulse;
