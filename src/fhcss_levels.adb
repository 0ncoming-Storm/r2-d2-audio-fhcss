with Ada.Numerics.Generic_Elementary_Functions;
with Fhcss_Tables;
with Fhcss_Tables_Fast;
with Fhcss_Tables_Robust;

package body Fhcss_Levels with SPARK_Mode => Off is
   package LF_Math is new Ada.Numerics.Generic_Elementary_Functions
     (Long_Float);

   Max_N          : constant := 3072;
   Band_Bin_Count : constant := 32;
   Coeff_Count    : constant := Channel_Count * Band_Bin_Count;
   type Win_Array is array (0 .. Max_N - 1) of Long_Float;
   type Coeff_Array is array (0 .. Coeff_Count - 1) of Long_Float;
   Pi : constant Long_Float := 3.14159265358979323846;
   Min_Db : constant Long_Float := -140.0;

   function Profile_N (P : Profile_Id) return Natural is
   begin
      case P is
         when Profile_Standard => return 1536;
         when Profile_Fast     => return 1024;
         when Profile_Robust   => return 3072;
      end case;
   end Profile_N;

   function Profile_First_Bin (P : Profile_Id) return Natural is
   begin
      case P is
         when Profile_Standard => return 20;
         when Profile_Fast     => return 14;
         when Profile_Robust   => return 40;
      end case;
   end Profile_First_Bin;

   function Profile_Energy (P : Profile_Id) return Long_Float is
   begin
      case P is
         when Profile_Standard =>
            return Long_Float (Fhcss_Tables.Template_Energy);
         when Profile_Fast =>
            return Long_Float (Fhcss_Tables_Fast.Template_Energy);
         when Profile_Robust =>
            return Long_Float (Fhcss_Tables_Robust.Template_Energy);
      end case;
   end Profile_Energy;

   function Make_Win (P : Profile_Id) return Win_Array is
      W : Win_Array := (others => 0.0);
      N : constant Natural := Profile_N (P);
   begin
      for I in 0 .. N - 1 loop
         case P is
            when Profile_Standard =>
               W (I) := Long_Float (Fhcss_Tables.Window (I));
            when Profile_Fast =>
               W (I) := Long_Float (Fhcss_Tables_Fast.Window (I));
            when Profile_Robust =>
               W (I) := Long_Float (Fhcss_Tables_Robust.Window (I));
         end case;
      end loop;
      return W;
   end Make_Win;

   function Make_Coeffs (P : Profile_Id) return Coeff_Array is
      C   : Coeff_Array;
      N   : constant Long_Float := Long_Float (Profile_N (P));
      Bin : Natural;
   begin
      for I in C'Range loop
         Bin := Profile_First_Bin (P) + I;
         C (I) := 2.0 * LF_Math.Cos
           (2.0 * Pi * Long_Float (Bin) / N);
      end loop;
      return C;
   end Make_Coeffs;

   Win_Standard  : constant Win_Array := Make_Win (Profile_Standard);
   Win_Fast      : constant Win_Array := Make_Win (Profile_Fast);
   Win_Robust    : constant Win_Array := Make_Win (Profile_Robust);
   Coeff_Standard : constant Coeff_Array :=
     Make_Coeffs (Profile_Standard);
   Coeff_Fast     : constant Coeff_Array :=
     Make_Coeffs (Profile_Fast);
   Coeff_Robust   : constant Coeff_Array :=
     Make_Coeffs (Profile_Robust);

   function To_Db (V : Long_Float) return Long_Float is
      D : constant Long_Float := 20.0 * LF_Math.Log
        (Long_Float'Max (V, 1.0E-7), 10.0);
   begin
      return Long_Float'Max (D, Min_Db);
   end To_Db;

   procedure Measure (Profile : Profile_Id;
                      Samples  : Sample_Array;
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
      N      : Natural;
      W      : Win_Array;
      C      : Coeff_Array;
      Sum2   : Long_Float;
   begin
      N := Profile_N (Profile);
      case Profile is
         when Profile_Standard =>
            W := Win_Standard;
            C := Coeff_Standard;
            Sum2 := Profile_Energy (Profile_Standard);
         when Profile_Fast =>
            W := Win_Fast;
            C := Coeff_Fast;
            Sum2 := Profile_Energy (Profile_Fast);
         when Profile_Robust =>
            W := Win_Robust;
            C := Coeff_Robust;
            Sum2 := Profile_Energy (Profile_Robust);
      end case;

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
            Coeff := C (Ch * Band_Bin_Count + K);
            S1 := 0.0;
            S2 := 0.0;
            for I in 0 .. N - 1 loop
               X := Long_Float (Samples (Samples'First + I)) * W (I);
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
           (2.0 * Band_Power / (Long_Float (N) * Sum2));
         Levels (Ch) := To_Db (Rms);
      end loop;
   end Measure;
end Fhcss_Levels;
