--  FH-CSS modulation and demodulation DSP (SPARK, no runtime errors).
with Fhcss_Types; use Fhcss_Types;
with Fhcss_Tables_Robust; use Fhcss_Tables_Robust;

package Fhcss_Dsp_Robust with SPARK_Mode is
   Robust_Symbol_Samples : constant := 3072;
   Robust_Bandwidth : constant := 500;
   Robust_Base_Frequency : constant := 625;

   function Reduce_Angle (Cycles : Float) return Float
     with Pre => Cycles >= -500.0 and Cycles <= 500.0,
          Post => Reduce_Angle'Result >= -10000.0
                  and Reduce_Angle'Result <= 10000.0;

   procedure Synthesize_Symbol (C      : Channel_Index;
                                S      : Symbol_Value;
                                Down   : Boolean;
                                Buf    : in out Sample_Array;
                                Offset : Natural)
     with Pre => Buf'First = 0
                 and then Buf'Last >= Robust_Symbol_Samples - 1
                 and then Offset <= Buf'Last - (Robust_Symbol_Samples - 1);

   procedure Synthesize_Frame (Frame : Frame_Plan;
                               Count : Frame_Count;
                               Buf   : in out Sample_Array)
     with Pre => Buf'First = 0
                 and then Count >= 1
                 and then Buf'Last = Count * Robust_Symbol_Samples - 1;

   function Corr_Metric (X     : Sample_Array;
                         Start : Natural;
                         Down  : Boolean) return Float
     with Pre => X'First = 0
                 and then X'Last >= Robust_Symbol_Samples - 1
                 and then Start <= X'Last - (Robust_Symbol_Samples - 1),
          Post => Corr_Metric'Result >= 0.0
                  and Corr_Metric'Result <= 2.5E27;

   procedure Demodulate (X           : Sample_Array;
                         Start       : Natural;
                         C           : Channel_Index;
                         Data_Nibble : out Nibble;
                         Snr_Ratio   : out Float)
     with Pre => X'First = 0
                 and then X'Last >= Robust_Symbol_Samples - 1
                 and then Start <= X'Last - (Robust_Symbol_Samples - 1),
          Post => Snr_Ratio >= 0.0 and Snr_Ratio <= 1.0E6;

   function Refine_Sync (X     : Sample_Array;
                         Start : Natural) return Natural
     with Pre => X'First = 0
                 and then X'Last >= 6 * Robust_Symbol_Samples + 24 - 1
                 and then Start <= X'Last - (6 * Robust_Symbol_Samples + 24 - 1),
          Post => Refine_Sync'Result <= Start + 24
                  and (if Start >= 24 then
                          Refine_Sync'Result >= Start - 24
                       else
                          Refine_Sync'Result >= 0);
private
   function C_Sin_D (X : Long_Float) return Long_Float
     with Import, Convention => C, External_Name => "sin", Global => null,
          Pre => X >= -10000.0 and X <= 10000.0,
          Post => C_Sin_D'Result >= -1.0 and C_Sin_D'Result <= 1.0;

   function C_Cos_D (X : Long_Float) return Long_Float
     with Import, Convention => C, External_Name => "cos", Global => null,
          Pre => X >= -10000.0 and X <= 10000.0,
          Post => C_Cos_D'Result >= -1.0 and C_Cos_D'Result <= 1.0;

   function C_Sin (X : Float) return Unit_Float
     with Pre => X >= -10000.0 and X <= 10000.0;

   function C_Cos (X : Float) return Unit_Float
     with Pre => X >= -10000.0 and X <= 10000.0;
end Fhcss_Dsp_Robust;
