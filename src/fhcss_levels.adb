with Ada.Numerics.Generic_Elementary_Functions;
with Fhcss_Tables;

package body Fhcss_Levels with SPARK_Mode => Off is
   package LF_Math is new Ada.Numerics.Generic_Elementary_Functions
     (Long_Float);

   N              : constant := Symbol_Samples;
   First_Bin      : constant := Base_Frequency * N / Sample_Rate;
   --  1000 Hz / 31.25 Hz bin spacing = 32 DFT bins per 1 kHz band.
   Band_Bin_Count : constant := (Bandwidth * N) / Sample_Rate;

   type Win_Array is array (0 .. N - 1) of Long_Float;
   type Coeff_Array is
     array (0 .. Channel_Count * Band_Bin_Count - 1) of Long_Float;
   Pi : constant Long_Float := 3.14159265358979323846;

   function Make_Win return Win_Array is
      W : Win_Array;
   begin
      for I in W'Range loop
         W (I) := Long_Float (Fhcss_Tables.Window (I));
      end loop;
      return W;
   end Make_Win;

   function Make_Coeffs return Coeff_Array is
      C   : Coeff_Array;
      Bin : Natural;
   begin
      for I in C'Range loop
         Bin := First_Bin + I;
         C (I) := 2.0 * LF_Math.Cos
           (2.0 * Pi * Long_Float (Bin) / Long_Float (N));
      end loop;
      return C;
   end Make_Coeffs;

   Win         : constant Win_Array := Make_Win;
   Coeffs      : constant Coeff_Array := Make_Coeffs;
   Window_Sum2 : constant Long_Float :=
     Long_Float (Fhcss_Tables.Template_Energy);
   Min_Db      : constant Long_Float := -140.0;

   function To_Db (V : Long_Float) return Long_Float is
      D : constant Long_Float := 20.0 * LF_Math.Log
        (Long_Float'Max (V, 1.0E-7), 10.0);
   begin
      return Long_Float'Max (D, Min_Db);
   end To_Db;

   procedure Measure (Samples  : Sample_Array;
                      Levels   : out Level_Array;
                      Rms_Db   : out Long_Float;
                      Peak_Db  : out Long_Float) is
      Sum_Sq : Long_Float := 0.0;
      Peak   : Long_Float := 0.0;
      X      : Long_Float;
      Coeff  : Long_Float;
      S0     : Long_Float;
      S1     : Long_Float;
      S2     : Long_Float;
      Power  : Long_Float;
      Band_Power : Long_Float;
      Rms    : Long_Float;
   begin
      Levels := (others => Min_Db);
      if Samples'Length < N then
         Rms_Db := Min_Db;
         Peak_Db := Min_Db;
         return;
      end if;

      for I in 0 .. N - 1 loop
         X := Long_Float (Samples (Samples'First + I));
         Sum_Sq := Sum_Sq + X * X;
         if abs X > Peak then
            Peak := abs X;
         end if;
      end loop;
      Rms := LF_Math.Sqrt (Sum_Sq / Long_Float (N));
      Rms_Db := To_Db (Rms);
      Peak_Db := To_Db (Peak);

      for Ch in Channel_Index loop
         Band_Power := 0.0;
         for K in 0 .. Band_Bin_Count - 1 loop
            Coeff := Coeffs (Ch * Band_Bin_Count + K);
            S1 := 0.0;
            S2 := 0.0;
            for I in 0 .. N - 1 loop
               X := Long_Float (Samples (Samples'First + I)) * Win (I);
               S0 := X + Coeff * S1 - S2;
               S2 := S1;
               S1 := S0;
            end loop;
            Power := S1 * S1 + S2 * S2 - Coeff * S1 * S2;
            if Power > 0.0 then
               Band_Power := Band_Power + Power;
            end if;
         end loop;
         Rms := LF_Math.Sqrt
           (2.0 * Band_Power / (Long_Float (N) * Window_Sum2));
         Levels (Ch) := To_Db (Rms);
      end loop;
   end Measure;
end Fhcss_Levels;
