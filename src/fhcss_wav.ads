--  WAV file I/O (48 kHz, 16-bit PCM, mono). Thin non-SPARK wrapper.
with Fhcss_Types; use Fhcss_Types;

package Fhcss_Wav with SPARK_Mode => Off is
   Wav_Error : exception;

   type Sample_Access is access Sample_Array;

   procedure Read_Wav (Path : String; Samples : out Sample_Access);
   procedure Free (Samples : in out Sample_Access);
   procedure Write_Wav (Path : String; Samples : Sample_Array);
end Fhcss_Wav;
