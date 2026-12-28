--  Live audio input level meters for the three modem bands of a profile.
--  Non-SPARK helper used only by the listening CLI for TUI diagnostics.
with Fhcss_Types; use Fhcss_Types;

package Fhcss_Levels with SPARK_Mode => Off is
   type Level_Array is array (Channel_Index) of Long_Float;

   procedure Measure (Profile : Profile_Id;
                      Samples : Sample_Array;
                      Levels  : out Level_Array;
                      Rms_Db  : out Long_Float;
                      Peak_Db : out Long_Float);
end Fhcss_Levels;
