SET XACT_ABORT ON;

BEGIN TRY
    BEGIN TRANSACTION;

    IF COL_LENGTH(N'dbo.work_shift', N'field_id') IS NULL
        ALTER TABLE dbo.work_shift ADD field_id INT NULL
            CONSTRAINT fk_work_shift_field REFERENCES dbo.field(field_id);

    IF COL_LENGTH(N'dbo.work_shift', N'position_id') IS NULL
        ALTER TABLE dbo.work_shift ADD position_id INT NULL
            CONSTRAINT fk_work_shift_position REFERENCES dbo.career_position(position_id);

    IF COL_LENGTH(N'dbo.work_shift', N'requirement_id') IS NOT NULL
        AND OBJECT_ID(N'dbo.employees_requirement', N'U') IS NOT NULL
        EXEC sys.sp_executesql N'
            UPDATE s
            SET s.field_id = COALESCE(s.field_id, r.field_id),
                s.position_id = COALESCE(s.position_id, r.position_id)
            FROM dbo.work_shift AS s
            INNER JOIN dbo.employees_requirement AS r ON r.requirement_id = s.requirement_id
            WHERE s.field_id IS NULL OR s.position_id IS NULL;';

    IF OBJECT_ID(N'dbo.staffing_plan', N'U') IS NULL
        CREATE TABLE dbo.staffing_plan (
            staffing_plan_id INT IDENTITY(1,1) PRIMARY KEY,
            field_id INT NOT NULL REFERENCES dbo.field(field_id),
            position_id INT NOT NULL REFERENCES dbo.career_position(position_id),
            target_count INT NOT NULL CHECK (target_count >= 0),
            CONSTRAINT staffing_plan_unique UNIQUE (field_id, position_id)
        );

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
